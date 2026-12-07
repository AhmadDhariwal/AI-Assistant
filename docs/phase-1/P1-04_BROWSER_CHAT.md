# P1-04 loopback browser chat

Run the server from the existing Python 3.12 project environment after supplying a valid owner token through a trusted local launcher. Use the disposable offline fixture to try the browser interface without opening the service database.

```powershell
$env:APP_ENV = 'test'
$env:DATABASE_URL = ':memory:'
$env:DEFAULT_MODEL_PROVIDER = 'mock'
python -m ai_assistant.api serve
```

From a second local process with the same owner token supplied through its environment, run `python -m ai_assistant.api pair`. Open [browser chat](http://127.0.0.1:8000/) and enter the one-use pairing code. The UI has a conversation list, history, composer, generation stop and task notifications. The fixture emits clearly labeled canned text through the lifecycle and SSE. P1-04 exposes inert approval and emergency-stop ports until their execution controls are integrated.

Browser sessions exist only in the paired tab and server memory. Reloading requires pairing again. SSE reconnects from an event ID while the cursor is retained and reads durable history when a cursor has expired. The in-memory fixture retains history for the life of the listener. Configured file storage uses the existing protected SQLite profile.

The optional real-browser test uses the installed Windows Chromium application, a disposable profile and only loopback requests. Run it with `P104_RUN_BROWSER_FIXTURE=1` on a host that permits local listeners, with port 8000 available.
