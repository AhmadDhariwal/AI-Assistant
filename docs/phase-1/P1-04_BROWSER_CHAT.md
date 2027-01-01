# P1-04 loopback browser chat

## PowerShell launcher

From Windows PowerShell 5.1 or PowerShell 7.2+, run the launcher from the project checkout.

```powershell
Set-Location 'D:\AI-Assistant'
.\scripts\Start-LocalAssistant.ps1
```

The launcher generates an owner credential, shares it with the server and pairing child processes through their environments, and starts an in-memory mock session. It waits for the child listener and its successful health check, displays the server PID, and opens the canonical browser address. Enter the one-use code shown in the launcher within 60 seconds. Type `pair` in that terminal to replace an expired code or `stop` to close the listener and storage cleanly. The assistant's local history lasts for the life of this fixture.

If port 8000 is occupied, the launcher exits without stopping or pairing with the listener already there. For a listener you started manually, use its existing terminal to shut it down before retrying. Use `-NoBrowser` if you want to open the canonical address yourself.

## Separate server and pairing commands

Run the server from the existing Python 3.12 project environment after supplying a valid owner token through a trusted local launcher. Use the disposable offline fixture to try the browser interface without opening the service database.

```powershell
$env:APP_ENV = 'test'
$env:DATABASE_URL = ':memory:'
$env:DEFAULT_MODEL_PROVIDER = 'mock'
python -m ai_assistant.api serve
```

From a second PowerShell window (Windows PowerShell 5.1 or PowerShell 7.2+), enter the running server's owner token using masked input.

```powershell
Set-Location 'D:\AI-Assistant'
$secureToken = Read-Host 'Owner token used by the running server' -AsSecureString
$env:LOCAL_API_TOKEN = [System.Net.NetworkCredential]::new('', $secureToken).Password
try {
    & .\.venv\Scripts\python.exe -m ai_assistant.api pair
} finally {
    Remove-Item Env:LOCAL_API_TOKEN -ErrorAction SilentlyContinue
}
```

Open [browser chat](http://127.0.0.1:8000/) and enter the one-use pairing code within 60 seconds. The helper needs the owner token in its own process environment. It reads no server database settings. HTTP 401 means the running listener rejected the token. The diagnostic includes the public error code and request ID when available. The `localhost` address displays a link to the canonical pairing address.

The UI has a conversation list, history, composer, generation stop and task notifications. The fixture emits clearly labeled canned text through the lifecycle and SSE. P1-04 exposes inert approval and emergency-stop ports until their execution controls are integrated.

Browser sessions exist only in the paired tab and server memory. Reloading requires pairing again. SSE reconnects from an event ID while the cursor is retained and reads durable history when a cursor has expired. The in-memory fixture retains history for the life of the listener. Configured file storage uses the existing protected SQLite profile.

The optional real-browser and Windows launcher fixture tests use the installed Windows Chromium application, a disposable profile, whichever installed PowerShell runtimes (`powershell` 5.1 / `pwsh` 7.2+) are available, and only loopback requests. Run them with `P104_RUN_BROWSER_FIXTURE=1` on a host that permits local listeners. If port 8000 is occupied, the fixture remaps its own connection while preserving the canonical browser origin and Host header.
