# Evidence and provisional ideas

A shortlist entry opens with two independent judgements. Research fit compares the call title and description with profile interests, expertise, methods, directions and supplied publications. A literal term in common is stronger evidence than a broad connection, such as a proposed link between dementia research and a human-health remit. A topic match can accompany a clear eligibility conflict.

Eligibility screening uses the call’s applicant evidence and the researcher’s stated role, host country, institution and career stage. The app flags explicit conflicts it recognises and leaves exceptions, contract details, institutional approval and team commitments for review. “Appears eligible” is reserved for a limited class of explicit, inclusive conditions. “Potentially eligible” means that a researcher should still check the listed conditions with the funder or research office. Ambiguous country entries and role-dependent international collaboration rules need human review. Each call links to its source. The app cannot certify eligibility.

## Three ways to use the designs

- **Worked example.** Three verified calls pair with Dr Bor’s public research profile. Nine editorial designs cover extension, cross-disciplinary and exploratory work. For example, the MRC extension asks whether grouping identically loaded sequences changes recall across adult age groups. It specifies a controlled behavioural comparison and identifies sample access and age-appropriate testing advice as outstanding.
- **Local proposal drafts.** Saved researcher information and retrieved call text feed a deterministic drafting routine. For the three worked schemes, a matching research phrase can select one of the nine tailored designs. Other records use general study designs scoped to the recorded objective and supplied background. These drafts give an initial question and practical checks for a researcher to edit. A broad or weak topic match needs a remit check before substantial development.
- **Live AI proposals.** An explicit AI request sends selected research fields, retrieved call evidence, feedback and, when supplied, a prior provisional draft to the OpenAI Responses API. Each result must contain three distinct directions, all required fields and verbatim references to both the call and the profile. Citation matching checks provenance. Researchers should review the model’s interpretation and every feasibility assumption.

## Optional live configuration

Use your own authorised OpenAI API key with model access. This installation defaults to `gpt-4.1-mini`; `OPENAI_MODEL` can select another Responses model with strict structured outputs. Save settings in the app’s private configuration and restart the local server. The app also accepts environment variables set before launch. Keep credentials and unpublished research out of this repository.

```ini
OPENAI_API_KEY=your-api-key
OPENAI_MODEL=gpt-4.1-mini
```

AI is optional. Local proposal drafts and worked examples need no provider account. When using live mode, the provider may charge your API account. The app sets `store: false`, limits prompt fields and output length, caches validated identical requests in server memory for one hour and limits request frequency. The provider’s own data handling policy still applies. Use only research material you are authorised to submit. A refusal, missing credential, rejected schema or unverified evidence quotation produces an error. The user can separately select local drafting.

The provider adapter in `assessment.py` uses a fixed HTTPS endpoint, server-side credentials, a strict JSON schema and no external tools. It treats retrieved pages as source data. Factual grounding checks cannot guarantee model correctness.

The provider request structure and model capabilities were checked against the official [Responses API reference](https://developers.openai.com/api/reference/resources/responses/methods/create), [structured outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs) and [GPT-4.1 mini model page](https://developers.openai.com/api/docs/models/gpt-4.1-mini). The release was tested using a mock response. Live inference requires a configured API key.

Run the component checks with `python3 -m unittest -v test_assessment`.
