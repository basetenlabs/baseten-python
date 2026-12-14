# Baseten Python SDK

[![PyPI](https://img.shields.io/pypi/v/baseten.svg)](https://pypi.org/project/baseten/)

Python SDK for Baseten. See the [API documentation](https://basetenlabs.github.io/baseten-python/) and [usage](#usage) below.

⚠️ SDK may change in incompatible ways between releases until the SDK reaches 1.0.

## Install

```bash
pip install baseten
```

## Usage

Current SDK only has barebones client. Here is usage example of the barebones underlying client:

```python
from baseten.client import ManagementClient

with ManagementClient(api_key="my-api-key") as client:
    for model in client.api.get_models().models:
        print(model.name)
```

Or for async:

```python
from baseten.client import AsyncManagementClient

async with AsyncManagementClient(api_key="my-api-key") as client:
    for model in (await client.api.get_models()).models:
        print(model.name)
```

## Sandboxes

`baseten.sandbox` creates and works with sandboxes. HTTP/2 is used when the `h2` package is installed, which is strongly recommended:

```bash
pip install "baseten" "httpx[http2]"
```

```python
from baseten.sandbox import SandboxClient

with SandboxClient(api_key="my-api-key") as client:
    sandbox = client.create()
    try:
        sandbox.fs.write(path="/tmp/hello.txt", content="hello")
        result = sandbox.process.exec(
            command="cat /tmp/hello.txt", wait_for_completion=True
        )
        print(result.stdout)
    finally:
        client.delete(name=sandbox.name)
```

To be told when a process ends instead of waiting for it, pass a `callback_url` and a `callback_secret` of at least 32 characters to `exec`. The sandbox then POSTs a signed `process.exited` webhook to that URL. Check and parse it in your receiver with the raw request body, and reject the request when the check fails:

```python
from baseten.sandbox import (
    SANDBOX_WEBHOOK_SIGNATURE_HEADER,
    SandboxWebhookError,
    verify_process_exited_webhook,
)


def handle_exit_webhook(body: bytes, headers: dict[str, str]) -> int:
    try:
        event = verify_process_exited_webhook(
            body=body,  # as received, before any JSON parsing
            signature=headers.get(SANDBOX_WEBHOOK_SIGNATURE_HEADER),
            secret=my_secret,
        )
    except SandboxWebhookError:
        return 401
    print(event.pid, event.status, event.exit_code)
    return 200
```

Look the header up case-insensitively, as most web frameworks do. Signed webhooks in this format need sandbox-api v0.2.70 or later. Older sandboxes sign with a different header, `X-Blaxel-Signature`, which this check does not accept.

`AsyncSandboxClient` is the same for async code. Operations the SDK does not wrap are available on the generated clients, through `client.raw_api` for the control plane and `sandbox.raw_api` for a sandbox. See the [API documentation](https://basetenlabs.github.io/baseten-python/) for the rest.

## Upgrading from 0.8.2 and earlier

Version 0.9.0 is a rewrite and shares no API with the earlier `baseten` releases.
Code written against 0.8.2 or earlier will not work. Pin `baseten<0.9` to keep it.
