from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

import httpx

import baseten.client.inferenceapi
from baseten.client._token_auth import (
    AsyncCredentials,
    AsyncCredentialsAuth,
    Credentials,
    CredentialsAuth,
    check_client_auth,
    credentials_origin,
)
from baseten.client._user_agent import with_user_agent

# model_id, chain_id and environment are joined into one DNS label of the
# inference host, so they may hold only what a label may hold. Anything else
# (".", "/", "?", "#", "@", ":") could move the request, and the credential
# sent with it, to another host.
_HOST_LABEL_PART = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")
_MAX_HOST_LABEL_LENGTH = 63


def _check_host_label_part(name: str, value: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str, not {type(value).__name__}")
    match = _HOST_LABEL_PART.fullmatch(value)
    if match is None:
        raise ValueError(
            f"{name} must contain only letters, digits and hyphens, "
            f"and must not start or end with a hyphen: {value!r}"
        )
    # The matched text, not value: a str subclass could format as something
    # other than what was checked.
    return match.group(0)


@dataclass(frozen=True)
class InferenceClientOptions:
    """Options for :class:`InferenceClient` and :class:`AsyncInferenceClient`.

    Obtain via :attr:`InferenceClient.options` to inspect the values a client
    was constructed with.
    """

    api_key: str | None
    """API key for authentication, or ``None`` when *credentials* is set."""

    headers: Mapping[str, str] | None = None
    """Additional headers to send on every request."""

    model_id: str | None = None
    """Model ID. Mutually exclusive with *chain_id*."""

    chain_id: str | None = None
    """Chain ID. Mutually exclusive with *model_id*."""

    environment: str | None = None
    """Environment name for regional routing (e.g. ``"production"``). Affects the base URL hostname."""

    base_url_override: str | None = None
    """Explicit base URL override. When set, *model_id*, *chain_id*, and
    *environment* are ignored."""

    credentials: Credentials | AsyncCredentials | None = None
    """Supplies short-lived access tokens, used in place of *api_key*."""

    @property
    def base_url(self) -> str:
        """The resolved base URL for the inference API."""
        if self.base_url_override is not None:
            return self.base_url_override
        return InferenceClient.default_base_url(
            model_id=self.model_id,
            chain_id=self.chain_id,
            environment=self.environment,
        )


class InferenceClient:
    """Synchronous client for the Baseten Inference API.

    Can be used as a context manager to ensure the underlying HTTP client is
    closed on exit.
    """

    @classmethod
    def default_base_url(
        cls,
        *,
        model_id: str | None = None,
        chain_id: str | None = None,
        environment: str | None = None,
    ) -> str:
        """Compute the default inference base URL.

        Args:
            model_id: Model ID. Mutually exclusive with *chain_id*.
            chain_id: Chain ID. Mutually exclusive with *model_id*.
            environment: Optional environment name.

        Returns:
            The computed base URL.

        Raises:
            ValueError: If both or neither of *model_id* and *chain_id* are
                provided, if a value contains anything other than
                letters, digits and hyphens, or if the values together are
                too long for a host name.
        """
        if (model_id is None) == (chain_id is None):
            raise ValueError("exactly one of model_id or chain_id must be provided")
        if model_id is not None:
            label = f"model-{_check_host_label_part('model_id', model_id)}"
        else:
            assert chain_id is not None
            label = f"chain-{_check_host_label_part('chain_id', chain_id)}"
        # An empty environment means none, as in the Go client.
        if environment is not None and environment != "":
            label += f"-{_check_host_label_part('environment', environment)}"
        if len(label) > _MAX_HOST_LABEL_LENGTH:
            raise ValueError(
                f"host label {label!r} is longer than "
                f"{_MAX_HOST_LABEL_LENGTH} characters"
            )
        return f"https://{label}.api.baseten.co"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        credentials: Credentials | None = None,
        headers: Mapping[str, str] | None = None,
        model_id: str | None = None,
        chain_id: str | None = None,
        environment: str | None = None,
        base_url_override: str | None = None,
        http_client_override: httpx.Client | None = None,
        close_http_client_on_close: bool | None = None,
    ) -> None:
        """Create a new synchronous inference client.

        Args:
            api_key: API key for authentication. Exactly one of *api_key* and
                *credentials* is required.
            credentials: Supplies short-lived access tokens in place of an
                API key, such as :class:`WorkloadIdentityCredentials`. A token
                is fetched for every request, so a long-lived client picks up
                refreshed tokens. It is sent only to this client's API host,
                and each request is sent once.
            headers: Additional headers to send on every request.
            model_id: Model ID. Mutually exclusive with *chain_id*.
            chain_id: Chain ID. Mutually exclusive with *model_id*.
            environment: Environment name for regional routing (e.g. ``"production"``).
            base_url_override: Override the computed base URL. When set,
                *model_id*, *chain_id*, and *environment* are ignored.
            http_client_override: Pre-configured httpx client. When provided,
                the caller is responsible for setting base URL and all
                headers.
                *credentials* still apply, but only to requests made
                through :attr:`api`, which sends a token to this client's
                base URL (or, if it has none, the resolved base URL).
                Requests sent on the HTTP client directly carry none.
            close_http_client_on_close: Whether :meth:`close` should close
                the underlying HTTP client. Defaults to ``True`` when the
                client is created internally, ``False`` when
                *http_client_override* is provided.
        """
        check_client_auth(api_key=api_key, credentials=credentials, headers=headers)
        self._options = InferenceClientOptions(
            api_key=api_key,
            headers=headers,
            model_id=model_id,
            chain_id=chain_id,
            environment=environment,
            base_url_override=base_url_override,
            credentials=credentials,
        )
        auth = (
            None
            if credentials is None
            else CredentialsAuth(
                credentials,
                origin=credentials_origin(
                    http_client_override, lambda: self._options.base_url
                ),
            )
        )
        if http_client_override is None:
            request_headers: dict[str, str] = {**(headers or {})}
            # Empty api_key is an advanced opt-out from sending Authorization.
            if api_key:
                request_headers["Authorization"] = f"Bearer {api_key}"
            # No read timeout, matching the JS and Go clients.
            self._http_client = httpx.Client(
                base_url=self._options.base_url,
                headers=with_user_agent(request_headers),
                timeout=httpx.Timeout(5.0, read=None),
                auth=auth,
            )
            self.close_http_client_on_close = (
                True
                if close_http_client_on_close is None
                else close_http_client_on_close
            )
        else:
            self._http_client = http_client_override
            self.close_http_client_on_close = (
                False
                if close_http_client_on_close is None
                else close_http_client_on_close
            )
        self._api = baseten.client.inferenceapi.ApiClient(self._http_client, auth=auth)

    @property
    def options(self) -> InferenceClientOptions:
        """Client options."""
        return self._options

    @property
    def http_client(self) -> httpx.Client:
        """The underlying HTTP client."""
        return self._http_client

    @property
    def api(self) -> baseten.client.inferenceapi.ApiClient:
        """The generated API client.

        The generated API surface is not covered by stability guarantees and
        may change between versions.
        """
        return self._api

    def close(self) -> None:
        """Close the client, optionally closing the underlying HTTP client."""
        if self.close_http_client_on_close:
            self._http_client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class AsyncInferenceClient:
    """Asynchronous client for the Baseten Inference API.

    Can be used as an async context manager to ensure the underlying HTTP
    client is closed on exit.
    """

    @classmethod
    def default_base_url(
        cls,
        *,
        model_id: str | None = None,
        chain_id: str | None = None,
        environment: str | None = None,
    ) -> str:
        """Compute the default inference base URL.

        See :meth:`InferenceClient.default_base_url` for details.
        """
        return InferenceClient.default_base_url(
            model_id=model_id, chain_id=chain_id, environment=environment
        )

    def __init__(
        self,
        *,
        api_key: str | None = None,
        credentials: AsyncCredentials | None = None,
        headers: Mapping[str, str] | None = None,
        model_id: str | None = None,
        chain_id: str | None = None,
        environment: str | None = None,
        base_url_override: str | None = None,
        http_client_override: httpx.AsyncClient | None = None,
        close_http_client_on_close: bool | None = None,
    ) -> None:
        """Create a new asynchronous inference client.

        Args:
            api_key: API key for authentication. Exactly one of *api_key* and
                *credentials* is required.
            credentials: Supplies short-lived access tokens, as for
                :class:`InferenceClient`.
            headers: Additional headers to send on every request.
            model_id: Model ID. Mutually exclusive with *chain_id*.
            chain_id: Chain ID. Mutually exclusive with *model_id*.
            environment: Environment name for regional routing (e.g. ``"production"``).
            base_url_override: Override the computed base URL. When set,
                *model_id*, *chain_id*, and *environment* are ignored.
            http_client_override: Pre-configured httpx async client. When
                provided, the caller is responsible for setting base URL
                and all headers.
                *credentials* still apply, but only to requests made
                through :attr:`api`, which sends a token to this client's
                base URL (or, if it has none, the resolved base URL).
                Requests sent on the HTTP client directly carry none.
            close_http_client_on_close: Whether :meth:`close` should close
                the underlying HTTP client. Defaults to ``True`` when the
                client is created internally, ``False`` when
                *http_client_override* is provided.
        """
        check_client_auth(api_key=api_key, credentials=credentials, headers=headers)
        self._options = InferenceClientOptions(
            api_key=api_key,
            headers=headers,
            model_id=model_id,
            chain_id=chain_id,
            environment=environment,
            base_url_override=base_url_override,
            credentials=credentials,
        )
        auth = (
            None
            if credentials is None
            else AsyncCredentialsAuth(
                credentials,
                origin=credentials_origin(
                    http_client_override, lambda: self._options.base_url
                ),
            )
        )
        if http_client_override is None:
            request_headers: dict[str, str] = {**(headers or {})}
            # Empty api_key is an advanced opt-out from sending Authorization.
            if api_key:
                request_headers["Authorization"] = f"Bearer {api_key}"
            # No read timeout, matching the JS and Go clients.
            self._http_client = httpx.AsyncClient(
                base_url=self._options.base_url,
                headers=with_user_agent(request_headers),
                timeout=httpx.Timeout(5.0, read=None),
                auth=auth,
            )
            self.close_http_client_on_close = (
                True
                if close_http_client_on_close is None
                else close_http_client_on_close
            )
        else:
            self._http_client = http_client_override
            self.close_http_client_on_close = (
                False
                if close_http_client_on_close is None
                else close_http_client_on_close
            )
        self._api = baseten.client.inferenceapi.AsyncApiClient(
            self._http_client, auth=auth
        )

    @property
    def options(self) -> InferenceClientOptions:
        """Client options."""
        return self._options

    @property
    def http_client(self) -> httpx.AsyncClient:
        """The underlying HTTP client."""
        return self._http_client

    @property
    def api(self) -> baseten.client.inferenceapi.AsyncApiClient:
        """The generated API client.

        The generated API surface is not covered by stability guarantees and
        may change between versions.
        """
        return self._api

    async def close(self) -> None:
        """Close the client, optionally closing the underlying HTTP client."""
        if self.close_http_client_on_close:
            await self._http_client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()
