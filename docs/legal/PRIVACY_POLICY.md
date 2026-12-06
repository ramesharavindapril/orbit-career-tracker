# Privacy Policy — Orbit (`orbitnet.in`)
**Status:** DRAFT TEMPLATE — **NEEDS LAWYER REVIEW**  
**Version:** 1.0  

1. **Data Collected:** Resumes and verified profile facts, connected email metadata/threads (when authorized), tracked jobs, interview prep notes, and LLM usage metadata (tokens, latency, estimated cost — never raw prompts/completions in `llm_usage`).
2. **BYO vs. Hosted LLM Data Flow:**
   - **Hosted Mode:** Selected resume/job/email text is sent to Orbit's configured LLM processor (e.g., Google Gemini / Anthropic / OpenAI) under server-side API terms.
   - **BYO-LLM Mode:** Your API key is encrypted at rest (`user_secrets`), decrypted per request only, and requests go directly to your chosen provider under your own provider account terms.
3. **Third-Party Processors:** Google (OAuth/Gmail/Calendar when connected), Telegram (opt-in notifications), and chosen LLM vendor(s).
4. **Retention, Export & Deletion Rights (Indian Digital Personal Data Protection Act):**
   - You may export all personal data (`GET /api/account/export`) or request hard deletion (`DELETE /api/account`) at any time.
   - Audit logs are retained for 90 days and anonymized upon account deletion; backups purge deleted user data within [INSERT BACKUP WINDOW — LAWYER REVIEW].
5. **Security Measures:** Envelope encryption for secrets, per-user tenant isolation, execution-time safety gates, and log redaction filters.
6. **Privacy Contact & Grievance Officer (DPDP Act):** `[Ramesh Aravind V — privacy@orbitnet.in — PLACEHOLDER FOR LAWYER REVIEW]`.
