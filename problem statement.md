### Problem Statement

Huvo AI onboards Indian real estate developers, brokers, and channel partners onto multilingual AI voice agents in 4–7 days ([BeBee JD](https://bebee.com/in/jobs/inside-sales-account-executive-huvo-ai-gurugram-haryana--t7xk-951935667)). On live calls, those agents answer buyer questions on carpet area, base price, floor rise, RERA possession dates, offers, and payment plans ([Huvo How It Works](https://huvo.ai/how-it-works)).

Keeping every project's agent factually accurate currently relies on heavy manual work: Huvo's own [Prompt Engineer JD](https://wellfound.com/jobs/4543729-prompt-engineer) states **60–70% of the role** is spent on prompt engineering, agent behaviour design, testing, and optimisation. Builders supply messy, frequently changing files — PDF brochures, Excel cost sheets, and WhatsApp price updates — and a single factual mistake on a recorded call creates real financial and legal risk:

* **Carpet vs. super built-up mix-ups:** Super built-up area is 30–50% larger than RERA carpet area ([Home-Run](https://home-run.co/bytes/super-built-up-vs-built-up-vs-carpet-area)). Under HARERA Gurugram's 2021 rules, false carpet-area claims carry penalties up to 5% of project cost for builders and RERA license revocation for brokers ([HARERA PDF](https://haryanarera.gov.in/regulations/Sale_of_ApartmentsFloors_in_a_Real_Estate_Project_on_the_basis_of_Carpet_Area.pdf)).
* **BSP vs. all-inclusive price shocks:** Brochure Basic Sale Price omits 10–20%+ in PLC, floor rise, EDC/IDC, parking, IFMS, GST, and stamp duty ([PropertyBouquet](https://propertybouquet.com/knowledge/bsp-explained-why-the-brochure-price-isnt-what-you-pay)).
* **Stale prices or amenities:** Quoting outdated rates or specs after a builder revision exposes developers to full refund-with-interest claims under RERA Section 12 ([DrawMagic](https://drawmagic.in/blog/2506-rera-penalties-for-non-compliant-property-ads)).
* **Unauthorized promises:** Agreeing to discounts, early possession, illegal open-parking sales, or loan approvals creates buyer disputes and legal liability ([MagickVoice](https://www.magickvoice.com/blog/ai-voice-agent-real-estate-india), [Listifyi](https://listifyi.com/blog/maharera-parking-rules-2026-why-builders-cannot-sell-open-parking-and-how-to-ver)).

**Core gap:** Huvo needs a reliable way to keep project facts accurate across messy, changing builder documents without spending 60–70% of Prompt Engineer time on prompt engineering, agent behaviour design, testing, and optimisation.

### Constraints

* **Budget: ₹0 (no money, no credit card).** All APIs, models, databases, and hosting must run on free tiers or locally.
* **Timeline:** Buildable as a clean working demo by one developer in 1–2 days.
* **Data access:** No private Huvo code, calls, customers, or live telephony audio — only public Indian real estate brochures, cost sheets, RERA records, and synthetic text.
* **Tech fit:** Must plug cleanly into Huvo's stack (Python / FastAPI) and stay lightweight enough for free-tier RAM and rate limits.
* **Proof:** Must show a clear, measurable result with an honest list of limits.