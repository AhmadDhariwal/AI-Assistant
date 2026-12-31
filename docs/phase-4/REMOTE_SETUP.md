# Remote access: setup and test

For the owner. Personal laptop and Android phone only. The company laptop never joins.

Remote access is **off** until you turn it on in Studio, and off again after 12 hours or a restart.

## Before you start

1. Close Studio. Save your work in other programs.
2. Have ready: the phone (charged, mobile data on, screen lock on), your Tailscale sign-in, and about
   45 minutes.
3. On the phone, turn off every other VPN app. **Android allows only one VPN. Another VPN app on the
   phone stops Tailscale.** This includes work, privacy and ad-blocking VPNs.

## Optional, before the test: close file sharing and WebDAV

This closes the WebDAV way out and makes the file sharing way out smaller, in case someone takes over the
gateway. Why, and what it does not do: [P4_STAGE2.md](P4_STAGE2.md#dns-file-sharing-and-webdav).

1. In a normal PowerShell window, look at what would change. This changes nothing:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1
   ```

2. If you agree, open PowerShell **as administrator** and run the same line with `-Apply` at the end.
3. To put everything back, run it there with `-Undo`.

After a restart of Windows or Tailscale, run step 1 again. If the two lines "Tailscale adapter" say `on`, run
`-Apply` again. This is expected, because Tailscale makes its adapter new at every start.

## The test, in one run

1. Open a **normal** PowerShell window, not as administrator. Run:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

   To see every step first without any change, add `-DryRun`.
2. Windows asks once for administrator rights. Choose **Yes**. A second window updates the gateway for a
   few minutes and then closes.
3. The script asks for the phone. On the phone, install **Tailscale** from the Play Store and sign in with
   the same account as on the laptop.
4. On the laptop, open <https://login.tailscale.com/admin/machines> and approve the phone. Read its address
   there. It starts with `100.`
5. Type that address in the script. This is the only value you type.
6. Open <https://login.tailscale.com/admin/acls/file>. Delete all the text, paste, and press **Save**. The
   script has already copied the right text. It goes on by itself when the policy has arrived.
7. Follow steps A to I in the window. They take about 25 minutes, with one 10-minute stream on mobile data.
   In step F you open three addresses, one after the other. All three must fail.
8. At the end the script copies the closed policy. Paste and save it on the same page. The text must be
   exactly:

   ```json
   {"acls": []}
   ```

   **Never save `{}` or an empty page. Tailscale then allows everything.**
9. Read the result in the window. `PASSED, OWNER DECISIONS NEEDED` is the expected good result: it lists the
   open decisions about DNS, file sharing and WebDAV. The result file is in `artifacts\p4-stage2`.

**If something goes wrong:** you do not have to do anything special. After an error, Ctrl+C or a closed
window, the script turns remote off, confirms that Tailscale Serve is empty and turns Shields Up on. Then
it asks for the closed policy. After a power cut, start the script again. It first finishes the old run.

**If the closed policy was not confirmed:** paste `{"acls": []}` on the policy page, save it, and start the script
again. It checks this first and starts no new test before. Connect Tailscale only if the script says that this is
safe now. If it says `DANGER`, leave Tailscale off.

**If it says `FAILED` and names a report:** that part did not finish or did not pass. Start the script again. If it
happens twice, report the result file.

**If it says that the Codex attestation changed:** choose Yes for administrator rights. The script removes
the gateway and Tailscale. Do not use Codex until this was checked.

## Pair a phone later

1. In Studio on the laptop: **Settings**, **Remote access**, **Turn on for 12 hours**, then **Pair a phone**.
2. Scan the code with the phone's camera and open it in Chrome. The code works for 60 seconds.
3. Press **Create passkey** and use your fingerprint, face or screen lock.
4. Compare the two numbers. Confirm on the laptop only if they are the same.
5. On the phone, press **Sign in with passkey**.

The address is always `https://studio.tail7a1eab.ts.net`. Do not rename the laptop in Tailscale. The
passkey belongs to that name.

## Lost or stolen phone

Do these at once, in this order:

1. On the laptop: Studio, **Settings**, **Remote access**, **Turn off**, then **Remove phone**.
2. Open <https://login.tailscale.com/admin/machines> from any computer and remove the phone.
3. Paste `{"acls": []}` at <https://login.tailscale.com/admin/acls/file> and save.
4. Sign the phone out of your Google account at <https://myaccount.google.com/device-activity>. The passkey
   can be stored there.
5. Lock or erase the phone at <https://www.google.com/android/find>.

If you are away from the laptop, start with step 2. It cuts the connection.

If you think that someone took over the gateway, also remove the phone in Studio and pair it again after the
gateway was installed again.

## If the phone does not connect

| What you see | What to do |
| --- | --- |
| The page does not load | Turn Tailscale on. Check for another VPN app. Check that remote is on in Studio. |
| "Not connected" | The laptop sleeps, is off, or remote has ended. Turn it on at the laptop. |
| "This phone is not paired" | Pair it again. This also happens after you clear Chrome's site data. |
| Studio says remote is unavailable | Read the reason in Studio. It names the setting that has to change. |
