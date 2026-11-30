# EU AI Act screening: Invoice figure extraction for sustainability questionnaires

> A preliminary screening against the EU AI Act, based only on the description and answers given on 30 November 2026 and on a summary of the law checked on 16 November 2026. It is not legal advice and does not confirm compliance.

## In short

The described use is within the Act's scope, has no identified prohibited or high-risk purpose, and generates short text summaries that may trigger transparency duties for AI-generated content.

## The result

**What was assessed:** A planned open-source software tool that uses general-purpose AI models to extract electricity consumption and cost figures from company invoice PDFs, checks them with code, and presents each figure and its source for human approval before reporting in supplier sustainability questionnaires.

**Risk tier:** Limited risk (transparency obligations). Allowed. People must be told when they deal with an AI system or with AI-generated content.

**Your role:** Provider. You develop the AI system, or have it developed, and offer it or put it into use under your own name. Providers carry most of the duties.

**How certain this is:** High. Every fact the result rests on comes from your own words or documents.

## What you must do

| What to do | Legal basis | From | Who acts |
|---|---|---|---|
| Design the system so the generated short summaries are marked as artificially generated in a machine-readable, detectable way, unless the summaries only assist standard editing or do not substantially alter the input or its meaning. The ledger provenance described does not itself establish that the summary text is marked. | Art. 50(2) | 2 August 2026 | A change to the AI system or how it is used |
| Take measures to support sufficient AI literacy for staff who will operate the tool. | Art. 4 | 2 February 2025 | Something your organisation does around the system |

## Recommendations (optional)

- **Ensure the summary text itself carries machine-detectable provenance or marking, and verify that it is preserved wherever that text is displayed or used; the currently described ledger record does not store the summaries.** This helps make the planned handling of generated summaries match the transparency requirement if the exception for non-substantial assistance does not apply. These are suggestions, not legal requirements.

## Dates that affect you

| Date | What applies | Status |
|---|---|---|
| 2 February 2025 | AI literacy measures for staff operating AI systems | In force |
| 2 August 2026 | General application of the AI Act, including transparency duties for generated content | In force |

## How we reached this result

### Does the AI Act apply to this system?

**Answer:** Yes. Yes. It uses an AI model to infer invoice figures and is intended for use in Finland and the EU.

The tool uses an AI model to produce extracted figures, and its intended output will be used in the EU. The AI Act applies to covered systems and uses connected to the EU.

> "A tool that reads a small company's electricity invoices (text PDFs) with an AI model, extracts consumption and cost figures with their source quote, checks them with code, and has a person approve each figure before they are reported in a supplier sustainability questionnaire."
> "Yes. I'm building it in Finland, and its intended users are small companies in Finland and the EU, so its output would be used in the EU."

**Legal basis:** Art. 3(1), Art. 2(1)

### What is your role: do you provide the system or use it?

**Answer:** Yes. Provider. The user is developing the application as an open-source project for release; there is no stated professional deployment by the individual.

The individual develops the AI system application and describes it as an open-source project, indicating it is intended to be made available under the individual's project. The facts do not establish that the individual uses it in a professional activity, so deployer status is not identified.

> "I'm building the tool myself, as an open-source project under the MIT licence."
> "It is being built by a private individual as an open-source project."

**Legal basis:** Art. 3(3)

### Does it do anything the AI Act bans?

**Answer:** No. No prohibited practice is indicated by the described invoice-extraction purpose and functions.

The described function extracts company invoice figures; the user says it does not decide about people and does not analyse biometric or behavioural information. No prohibited purpose is indicated on these facts.

> "The AI model does not make decisions about people."
> "No. It reads text from PDF invoices only, with no faces, voices or behaviour."
> "No. The output is energy and emissions figures for a company, not a decision about a person."

**Legal basis:** Art. 5

### Is it part of, or itself, a product covered by EU product-safety law, such as a medical device or machine?

**Answer:** No. No. It is standalone software and not part of a regulated physical product.

The stated use is standalone invoice-processing software, not an AI system that is itself or a safety component of an Annex I regulated product.

> "No. It is software only, and not part of any regulated physical product."

**Legal basis:** Art. 6(1), Annex I

### Is it used in one of the areas the AI Act lists as high-risk?

**Answer:** No. No. It extracts company energy and cost data for sustainability reporting, not an Annex III decision area.

The tool prepares company energy and cost figures for questionnaires. The described output is not used for an Annex III listed decision about employment, education, essential services, law enforcement, migration, justice, biometrics, or critical infrastructure.

> "A tool that reads a small company's electricity invoices (text PDFs) with an AI model, extracts consumption and cost figures with their source quote, checks them with code, and has a person approve each figure before they are reported in a supplier sustainability questionnaire."
> "No. The output is energy and emissions figures for a company, not a decision about a person."

**Legal basis:** Art. 6(2), Annex III

### Does an exception take it out of the high-risk tier?

**Answer:** Does not apply. Not applicable because the described purpose does not fall in an Annex III area.

The exception is assessed only for a use that first falls within Annex III; that condition is not met on the described purpose.

> "A tool that reads a small company's electricity invoices (text PDFs) with an AI model, extracts consumption and cost figures with their source quote, checks them with code, and has a person approve each figure before they are reported in a supplier sustainability questionnaire."

**Legal basis:** Art. 6(3)

### Must people be told they are dealing with AI, or with AI-generated content?

**Answer:** Yes. Yes, provisionally: the model generates short text summaries. The stated machine-readable ledger record describes provenance for figures, but the summaries themselves are not stored there; whether it marks those generated summaries as required remains a point to verify in implementation.

A provider of a system that generates synthetic text must mark its output in a machine-readable, detectable way, except for specified editing or non-substantial-change cases. The summaries are generated text and the stated provenance record concerns ledger figures rather than the summaries, so the design should provide detectable marking for the generated summaries unless the exception applies.

> "The model returns an exact quote from the invoice and a short one-line summary next to each figure."
> "The short summaries aren't stored in the ledger or published."
> "But every figure in the ledger carries a machine-readable record of how it got there: the method (extracted by a model, manual by a person, or computed by code), the model or tool named, its status, and an append-only log of every human edit."

**Legal basis:** Art. 50(2)

### Which general-purpose AI model does it use, and do you change that model?

**Answer:** Yes. It is planned to use OpenAI models through an API and possibly components of the GAIK toolkit; the user says the models are used unmodified, with no fine-tuning or retraining.

The user identifies general-purpose models accessed through an API and says they are not modified. The model-provider duties are not thereby transferred to this application developer merely by using the models downstream.

> "OpenAI models through their API (for example GPT-6 Luna, GPT-6.2 Sol), and possibly components from the open-source GAIK toolkit."
> "No fine-tuning and no retraining. The models are used as they are."

**Legal basis:** Art. 3(63), Art. 53

## What would change the result

- If If the tool is extended to rank, assess, or monitor workers or job applicants, rather than only extract company invoice figures., the use case would become High-risk.
- If If it is used to assess eligibility for essential public services or benefits, creditworthiness, or life or health insurance risk and pricing., the use case would become High-risk.
- If If it is extended to biometric identification, categorisation, or emotion recognition., the use case would become High-risk.

## Open questions

- Whether the generated short summaries only assist standard editing or do not substantially alter the invoice input or its meaning, which affects the exception to machine-readable marking.
- Whether the open-source project will in fact be made available on the EU market or put into service under the developer's name; provider status is based on the present description of the project as open source.

## Related rules to check

- Real invoices may contain a sole trader's name or address; check GDPR requirements for personal data, including lawful basis and any applicable data-protection impact assessment.

---

Preliminary screening based on the user's description and answers as recorded in this session. Not legal advice. The reference was last verified on 2026-11-16; later changes are not reflected.
