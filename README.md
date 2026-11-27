# Research Opportunity Navigator

**Turn a funding call into three research questions you could actually investigate.** Research Opportunity Navigator is a local browser app for researchers choosing what to apply for. It brings the funder’s scope, applicant criteria and award terms together with a researcher’s publications, interests and available resources. Each proposed project identifies the evidence behind it, what is missing and a practical next step.

An independent research prototype developed by Dr Daniel Bor, a researcher at Queen Mary University of London. The project carries no University endorsement.

![The local explorer showing three checked calls for the public example](docs/explorer.png)

[Open the public read-only demonstration](https://research-opportunity-navigator-demo.chen-bor-5743.chatgpt.site) · [Read the competition submission](docs/submission.md)

## A worked example

Dr Bor’s published work on encoding strategies and working memory gives the MRC applicant-led research grant a concrete starting point. One provisional question asks whether grouping the same items changes recall differently across adult age groups. The design varies sequence structure while holding item load constant. Access to an age-diverse sample, ethics review and appropriate testing advice remain outstanding. A pilot would establish whether participants actually group the stimuli as intended. The app separately flags the host and contract conditions that a lead applicant must verify.

The public example covers **MRC applicant-led research grants, ESRC Explore and Wellcome Discovery Awards**. All three pages showed rolling opportunities when checked on 27 November 2026. Nine worked proposals use a fixed public profile. Switching to the live workspace uses the active local profile and freshly retrieved or cached records. [Source notes and call links](SOURCES.md) · [Example digest](docs/example-digest.txt) · [60-second walkthrough](docs/walkthrough.md)

![One MRC proposal with its source objective, profile evidence, resource gaps and scope](docs/proposal.png)

## Install and launch

On Linux or macOS, use **Python 3.10 or later**, Git, a browser and internet access for the initial dependency installation. Linux was used for verification. Download and extract the GitHub source ZIP, or clone the repository. From the project directory run:

```sh
./launch
```

The launcher creates a virtual environment, installs the dependencies and opens **http://127.0.0.1:8765/**. Select **Try an example** or open **http://127.0.0.1:8765/example** directly. The example works without funding network access after installation. Use **Researcher profile → Use public example as new profile → Save profile & preferences** to try that background against live calls.

To start without opening a tab, use `./launch serve`. Use `./launch serve --port 8766 --open` if port 8765 is busy. Ctrl-C stops a foreground server. If Linux reports that venv is missing, install your distribution’s Python venv package (for example `python3-venv` on Ubuntu). If permissions were lost when extracting a ZIP, use `bash launch`.

Windows users with Python and an IANA timezone database can run the server directly in PowerShell. The following setup installs the timezone database as well:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt tzdata
.venv\Scripts\python app.py serve --open
```

To update a Git checkout, stop the server, run `git pull --ff-only`, then `./launch`. For a ZIP installation, extract the new release into a fresh directory and launch from there. Restart or reinstall an enabled background service if the path or environment changed. The database lives outside the project.

## Choose how widely to search

Open **Opportunity explorer → Search coverage**. Start with **UKRI only**, **UKRI + Wellcome**, **UK-focused** or **All catalogues**, then tick individual funders. For example, start with UKRI + Wellcome, tick **Leverhulme Trust** and **John Templeton Foundation**, and choose **Save coverage & search**. Profiles retain independent choices for manual searches and scheduled digests.

**UK institution role** filters both the live explorer and digests. Choose lead institution, partner only, excluded, or unconfirmed. Open the eligibility panel to see the supporting statement. A UK role still requires checks against the particular institution, applicant and call. The default includes every role.

![Funding sources and depth controls for the active profile](docs/coverage.png)

**Quick** checks a short sample. **Standard** is the default for new installations. **Deep** follows more directory pages and searches up to 2,000 listings at each of the EU and US portals. Leave the portal keyword blank for broad discovery. Enter a public term such as `cognition` to search those two remote indexes before their caps apply. The explorer’s separate search box filters downloaded records locally. Profile biographies and unpublished interests stay on this computer during discovery.

You can extend the catalogue with up to eight public funding directory pages or RSS/Atom feeds per profile. The app reads same-site grant and fellowship links on a directory page. These leads carry an uncertain status and stay out of scheduled digests. Check the publisher page before assessing them. For a publisher without a supported interface, paste its objectives and eligibility criteria with a source link. [Source catalogue and limits](SOURCES.md)

## The local workflow

1. **Profile.** Create or switch researchers in the local workspace. Paste publications or a summary, describe methods and list confirmed resources. Profile URLs are references. “Suggest expertise” extracts terms from your text for you to edit before saving. Import/export JSON in the profile view. Funding preferences include size and currency, grant type, funders, host terms, role, deadline and preparation time, duration, collaboration, research direction and digest length.
2. **Discover.** Refresh searches the selected official catalogues and directories. Search cached records by title, topic or funder and filter by status. Closed calls are hidden initially. The explorer shows the ten best matches first. Under Funding preferences, enter priority topics such as “cognitive reserve, ageing”. After screening out hard filter mismatches, open or uncertain calls without a known disqualification rank above closed or ineligible calls. Within each group the order follows the number of matching priority phrases, research fit, preferred funders and shared research terms. Each card explains its match. Optional geographic and institutional terms match the wording in the call. Calls can also be added by approved UKRI/Wellcome URL or locally pasted text.
3. **Assess.** Open a call to inspect the deadline, award basis, source and check date. Compare topic overlap separately from applicant criteria. The app shows checks and unresolved conditions. The research office and funder should confirm eligibility.
4. **Develop.** Draft an established extension, interdisciplinary project and exploratory direction. Each has a question, call objective, profile grounding, method, outputs, missing resources, uncertainty, next step and approximate scope. Local drafts use explainable rules and worked designs. Optional model generation accepts feedback and validates its structured result. Save, dismiss, restore or export calls and ideas. The saved library keeps a snapshot of each saved item.
5. **Digest.** Preview or download text at any time. Live digests select recently checked, relevant or shortlisted calls, exclude explicit eligibility conflicts, and include a provisional idea and next step when the profile supports it. Pasted calls and worked examples stay out of scheduled messages. Digest limits apply after new, changed and reminder checks.

## Optional external services

| Feature | Local default | Optional connection |
| --- | --- | --- |
| Funding | Stored examples and local cache | Refresh reads selected public funder pages, grant portals and optional publisher feeds. No key required. |
| Proposals | Three local drafts grounded in the call and profile | Explicit AI generation sends selected profile and call fields to the OpenAI Responses API. Choose a compatible model with `OPENAI_MODEL`. |
| Email | Preview and text download, delivery disabled | A verified Resend sender and API key enable explicit tests and scheduled delivery. A Codex subscription supplies neither provider credential. |

Create the private config once, then edit it locally:

```sh
install -d -m 700 ~/.config/research-opportunity-navigator
cp -n .env.example ~/.config/research-opportunity-navigator/config.env
chmod 600 ~/.config/research-opportunity-navigator/config.env
```

For AI, set `OPENAI_API_KEY` and optionally `OPENAI_MODEL`. For email, set `RESEND_API_KEY` and `RESEND_FROM`. Restart the app and any worker. API use can incur provider charges. No account signup or payment is needed for the local workflow. [AI configuration and validation](IDEAS.md) · [Email setup and troubleshooting](MAIL.md)

**Scheduled digests.** In **Digest & delivery**, save your intended recipient, select cadence, local time and timezone, then explicitly enable delivery. The default is weekly, Monday 09:00 Europe/London, with up to five new calls and reminders off. Weekly new calls must have been first discovered locally within the last seven days. Refreshing a known call preserves its discovery date. Older installations treat existing calls of unknown age as a baseline. Empty digests are skipped. A test requires a separate click. Pause or disable in the same view. The computer must be awake, online and running the worker. The service handles missed runs and records outcomes in SQLite. An API acceptance records a provider message ID. Delivery to an inbox requires a separate check.

```sh
# Foreground worker, independent of any browser tab
./launch worker

# Or install a Linux user service and start it at login
.venv/bin/python mailer.py install-service
systemctl --user status research-opportunity-navigator.service
systemctl --user disable --now research-opportunity-navigator.service
```

## Local storage and coverage

The server binds to IPv4 loopback. Profiles, settings, cached calls, saved material and delivery history are in `~/.local/share/research-opportunity-navigator/workspace.sqlite3`. Set `RON_DATA_DIR` to use a different private directory. Place it outside any synchronised folder if the data should stay solely on this computer. The private config and research data are separate from the Git checkout. Profile JSON exports contain the fields you supplied, including unpublished text. Export them deliberately. **Researcher profile → Local data settings** clears workspace data after a typed confirmation. Manage the private credentials file separately.

Live coverage includes research councils, charitable foundations, cross-funder directories and multi-agency EU and US portals. Source errors are shown alongside successful results. Cached records retain their individual check dates. Page layout changes can interrupt retrieval. Unknown amounts remain unknown. Award comparisons use compatible total awards, distinguish annual and programme budgets, and perform no currency conversion. Fit screening uses terms and broad research-area matches. Eligibility screening handles only a subset of source conditions. General local idea drafts need further scientific and costing review. [Coverage, amounts and provenance](SOURCES.md)

## Verification

The release was exercised on Linux with Python 3.12 and Chrome. All 64 offline regression tests passed. A deep scan on 27 November 2026 retrieved 1,689 source records across ten catalogues. The live browser journey created a profile from the public example, saved a funder preference, checked a broad search, switched to UKRI only and then selected four sources, tested an additional publisher directory, inspected MRC evidence, drafted three ideas locally, saved a call and idea, reloaded the library, previewed a digest and downloaded the example. A 390-pixel viewport check passed. Scheduler checks included DST transitions, a restart, missed runs, provider failure and duplicate suppression. A temporary systemd worker produced a heartbeat across a restart. **Live AI inference and Resend delivery were unverified** because no credentials were configured. No email was sent.

```sh
.venv/bin/python -m unittest discover -v
# Optional browser verification in an isolated temporary workspace
.venv/bin/python -m pip install playwright
.venv/bin/python -m playwright install chromium
.venv/bin/python browser_smoke.py
```

Pass `--chrome /path/to/chrome` to use an installed Chrome. Pass `--capture` to regenerate the public example screenshots and digest. The browser smoke test reads live funding pages and therefore needs network access. Unit tests use local fixtures and recording providers.
