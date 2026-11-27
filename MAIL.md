# Optional email digests

Search, shortlist, preview and download work locally without an email account. The optional background worker refreshes live funding results using the profile’s search preferences, uses the profile’s selected catalogues, depth and portal keyword, selects digest items, then sends a plain-text email through Resend over HTTPS. Stored examples and unverified custom publisher leads stay out of scheduled mail. The computer must be awake, online and running the worker for scheduled delivery.

Weekly **New only** uses the last seven days of local discovery history and skips calls already emailed to that profile. It follows the dashboard ranking and sends up to the configured limit. Publication dates are unavailable for some sources. Calls cached before discovery tracking began have unknown dates and stay out of the weekly new list. Leave deadline reminders off to receive each call once. An empty digest produces a skipped run in delivery history.

## Set up a sender

1. Use a Resend account with an authorised, verified sender domain. Create a **sending access** API key scoped to that domain. Use a sender address on that domain. This setup needs no university mailbox password. [Resend domain verification](https://resend.com/docs/dashboard/domains/introduction) · [API keys](https://resend.com/docs/dashboard/api-keys/introduction)
2. From the installed project, run the following commands to create your private configuration file. If the file already exists, `cp -n` preserves its values.

   ```sh
   install -d -m 700 ~/.config/research-opportunity-navigator
   cp -n .env.example ~/.config/research-opportunity-navigator/config.env
   chmod 600 ~/.config/research-opportunity-navigator/config.env
   ${EDITOR:-nano} ~/.config/research-opportunity-navigator/config.env
   ```

3. Fill in `RESEND_API_KEY` and `RESEND_FROM`. Use a bare email address in `RESEND_FROM`. Stop and relaunch the local app after editing this file. If the worker is installed, restart it with the command below.
4. Open the digest settings for your own saved profile. Enter your intended recipient and save. Review the digest preview. **Send test email** explicitly requests a short connectivity test to the saved recipient. This action leaves the schedule unchanged. Check the recipient’s inbox and the provider’s delivery logs. A successful API response records **Provider accepted** with a message ID. Inbox delivery requires confirmation from the provider or recipient. [Resend Send Email API](https://resend.com/docs/api-reference/emails/send-email)
5. Select the frequency, local day, time, timezone and digest rules. Choose **Enable** and start the worker. Without both configuration values, the app displays **Email delivery not configured** and keeps scheduling inactive.

The provider receives the sender, recipient, email subject and plain-text digest including funding links and the fit explanation. The private config, schedule, local recipient and delivery history belong on your computer. Keep your config file and database out of Git and public exports.

## Run the worker

From the project directory, use `./launch worker` for a foreground session. It continues without a browser tab. Press Ctrl-C to stop that session.

On Linux with a user systemd session, install dependencies by running `./launch` once. In another terminal run:

```sh
.venv/bin/python mailer.py install-service
```

This installs a user service, starts it now and configures it to start at login. It uses the same installed app, virtual environment, private config and default database as the web interface. If you move the checkout or recreate the virtual environment, rerun the installer. A custom `RON_DATA_DIR` must match in both processes. Set it for the service using `systemctl --user edit research-opportunity-navigator.service` with a `[Service]` section and an `Environment="RON_DATA_DIR=/absolute/path"` line, then restart the unit.

```sh
systemctl --user status research-opportunity-navigator.service
systemctl --user restart research-opportunity-navigator.service
systemctl --user stop research-opportunity-navigator.service
systemctl --user start research-opportunity-navigator.service
systemctl --user disable --now research-opportunity-navigator.service
journalctl --user -u research-opportunity-navigator.service -n 30
```

**Pause** suspends one profile and preserves its preferences. **Resume** calculates its next local occurrence. **Disable** turns off scheduled delivery for that profile. Selecting **Manual** also deactivates recurring delivery. The worker may serve several local profiles. Stopping it suspends them all. Disabling the unit also removes automatic start at login. An email request already accepted by the provider cannot be withdrawn.

## Timing and duplicate control

- Weekly delivery defaults to Monday at 09:00 in Europe/London. Daily, fortnightly and monthly recurrence use local calendar dates. A monthly day beyond the end of the month falls on the last day. Fortnightly uses the selected weekday on a 14-day cadence.
- The worker checks approximately every 30 seconds. It stores the next run in UTC and calculates future occurrences in the selected IANA timezone. A skipped local time moves to the first valid minute. A repeated local time occurs once at its earlier instant.
- The first digest includes the current matching calls, up to the smaller of the profile and digest limits. **New** means first included for this profile. **Updated** means its material funding details changed since an earlier digest. Optional reminders cover deadlines within seven calendar days and occur once per call and deadline. Empty digests record **Skipped**.
- After downtime the worker makes one current catch-up selection per due profile. It advances to the next future slot. It records the exact envelope, item versions and a unique idempotency key in SQLite before sending. Temporary errors retry the same envelope with the same key. Ambiguous receipts stop retrying after 23 hours and remain suppressed for the affected versions. Check the provider dashboard for their actual outcome. Resend retains idempotency keys for 24 hours. [Resend idempotency](https://resend.com/docs/dashboard/emails/idempotency-keys)
- A provider rejection records the status and a configuration hint. Retryable network failures require a running worker, including failures following an explicit test. Pause or disable to cancel pending requests. The local history shows the ten most recent events, including attempts and skipped runs.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| Email delivery not configured | Confirm both variables in the private config, the sender’s address format and that both processes were restarted. |
| Worker inactive | Start the foreground worker or user service. Status uses its latest SQLite heartbeat and expires after four minutes. Both processes must share the same data directory. |
| Next run passed | Wake the computer, restore connectivity and start the service. Reopen digest settings to see its next run and last outcome. |
| HTTP 401 or 403 | Check the API key, sending permissions and verified sender domain. |
| HTTP 429 or network failure | Check provider quota and connectivity. The worker applies bounded retry delays and uses the original request key. |
| No digest | Check source coverage and errors, profile preferences, sent versions, current deadlines and preview. |
| Provider accepted but no inbox message | Look up the recorded message ID in Resend, verify the recipient and check spam or institutional filtering. |
| User systemd unavailable | Run `./launch worker` in a logged-in terminal. Start-on-login automation supplied here targets Linux systemd. |

Run `.venv/bin/python -m unittest -v test_mailer` to exercise recurrence, persistence, catch-up and retry behavior against a recording provider. These tests do not contact Resend.
