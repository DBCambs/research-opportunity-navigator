# UK funding discovery

Each profile can select any combination of these sources. Depth controls how much of each directory the app reads. The counts below are retrieval limits; individual directories can contain fewer records. Topic, budget, stage and deadline checks use the returned material locally.

| Source | Quick | Standard | Deep | What the app reads |
| --- | ---: | ---: | ---: | --- |
| UKRI | 6 | 24 | 150 | Open Funding Finder listings in publisher order, across pages, plus the watched MRC applicant-led and ESRC Explore schemes. Duplicate links are fetched once, with up to three simultaneous detail requests. |
| Wellcome | 3 | 12 | 60 | Scheme links from the live funding catalogue and terms from the linked scheme pages. If the catalogue fails, the app checks three previously identified schemes and reports the catalogue error. |
| GOV.UK Find a Grant | 10 | 30 | 150 | Results for the fixed public directory term “research”, across government departments and agencies. Some results have only a peripheral connection to academic research. |
| Dementia Researcher | 8 | 30 | 120 | The live Dementia Researcher directory of dementia and related funding. It includes multiple charities, public funders and international schemes. |

**A Deep check on 27 November 2026** retrieved 128 UKRI records, nine Wellcome schemes, 71 GOV.UK records and 73 Dementia Researcher listings. These counts include closed or uncertain entries and represent records per directory. A scheme can be cross-listed by more than one publisher.

## Reading the evidence

- **UKRI** uses the published closing instant and status on the individual opportunity page. It preserves costing qualifiers and distinguishes total scheme budgets from award amounts. A partial index or detail failure leaves the successfully read pages available and records the error. [UKRI Funding Finder](https://www.ukri.org/opportunity/?filter_status%5B%5D=open)
- **Wellcome** uses directory status badges and the linked scheme's applicant, duration and funding terms. A scheme with partner-specific dates stays uncertain unless the page establishes a current status. Closed competition badges and permanent rolling schemes are handled separately. [Wellcome scheme directory](https://wellcome.org/research-funding/schemes)
- **GOV.UK** publishes applicant categories and locations alongside a funding organisation, application window, award range and scheme budget. The adapter only compares unqualified numeric per-award ranges, and suppresses figures that the description calls illustrative or uncapped. The published time fields supply the deadline instant. Qualifying text can leave the deadline unresolved. Cross-listed funder pages may provide more current or more detailed guidance. [GOV.UK research listings](https://www.find-government-grants.service.gov.uk/grants?searchTerm=research)
- **Dementia Researcher** is a curated directory on the NIHR domain. Its individual listing links identify the evidence source. The relevant funder is recorded separately. The national NIHR funding website returned HTTP 403 during verification, so this option covers the Dementia Researcher directory. Its display dates can include administrative placeholders for rolling grants. The adapter records a deadline only when the summary identifies a dated closing point. Directory summaries with an explicit rolling label are shown as rolling. Other listings can have uncertain status, including those with a future deadline. Detailed eligibility and the original funder guidance need checking before an application. [Dementia Researcher funding calls](https://www.dementiaresearcher.nihr.ac.uk/funding-calls/)
