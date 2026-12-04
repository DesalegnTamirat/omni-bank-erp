# Bunna Survey & Anonymous Feedback (`custom_bunna_survey`, Odoo 19)

Extends Odoo 19 `survey` for Bunna Bank S.C. (BRD Module 13: Survey & Anonymous Feedback).

## Traceability Table (BRD Area → Implementation)

| BRD Area | Implementation |
|---|---|
| Part A: Survey Config, Lifecycle (`Draft -> Published -> Active -> Closed -> Archived`), Types (`Anonymous`/`Identified`), Audience, Period | `models/survey_survey.py`, `views/survey_survey_views.xml`, `data/ir_cron.xml` |
| Part A: Question Bank & Types (Dropdown, Likert, Yes/No, etc.) | `models/question_bank.py`, `wizard/question_bank_wizard.py`, `views/question_bank_views.xml` |
| Part B: Auto-Assignment, One-Way Marker, Notifications, Late Policy, Duplicate Prevention | `models/survey_cycle.py`, `models/survey_user_input.py`, `controllers/survey_main.py` |
| Part C: Sentiment Analysis, Lexicon, Tags, Cycles, Executive Summary, PDF/XLSX/CSV Exports | `models/sentiment_service.py`, `models/bunna_survey_dashboard.py`, `wizard/survey_export_wizard.py`, `report/survey_executive_report.xml` |
| Part D: Public Anonymous Feedback (`/bunna/feedback`, no tracking/replies, scrubbed images, rounded timestamps, HR workflow) | `models/feedback.py`, `controllers/feedback_portal.py`, `views/feedback_templates.xml`, `views/feedback_views.xml` |
| Part E: Multi-channel Notifications & Admin Alerts | `models/survey_user_input.py`, `data/mail_template.xml`, `models/survey_survey.py` |
| Part F: Security Matrix, Record Rules & Audit Log | `security/security.xml`, `security/ir.model.access.csv`, `models/survey_audit.py` |
| Bunna Branded UI & OWL Dashboard | `static/src/js/bunna_survey_dashboard.js`, `static/src/xml/bunna_survey_dashboard.xml`, `static/src/scss/*`, `views/survey_templates_bunna.xml` |

## Security Matrix (Group × Model × CRUD)

| Model | Survey Owner | HR Survey Admin | Closure Admin | Feedback Handler | Feedback Manager |
|---|---|---|---|---|---|
| `bunna.question.bank` / `category` / `answer` | R | CRUD | CRUD | — | — |
| `bunna.survey.cycle` | R | CRUD | CRUD | — | — |
| `bunna.survey.audit.log` | RC | RC | RC | — | — |
| `bunna.survey.participation` | R (base) | CRUD | CRUD | — | — |
| `bunna.sentiment.lexicon` / `bunna.response.tag` | — | CRUD | CRUD | — | — |
| `bunna.feedback` | — | — | — | RU (own/category) | CRUD (all) |
| `bunna.feedback.category` | — | — | — | R | CRUD |
| `bunna.feedback.status.log` | — | — | — | RC (own/category) | CRUD (all) |

## Manual Test Checklist
- **Phase A**: Create survey, set `Anonymous` type, add questions from Question Bank, preview, Publish → Activate → Close → Archive → Reopen (Closure Admin only).
- **Phase B**: Configure target audience (department, category, work location, grade), Assign to Audience, verify email + inbox + toast notification, test duplicate submission block on anonymous survey.
- **Phase C**: Submit open-text answers, verify sentiment label/score, check min group size suppression (`< 5`), generate Executive Summary, export PDF/XLSX/CSV.
- **Phase D**: Submit `/bunna/feedback` without login, verify no tracking code or reply thread, verify HR workflow (`Submitted -> Under Review -> Reviewed -> Actioned -> Closed`).
- **Phase E/F**: Check Audit Log tab on survey and verify zero respondent identity on anonymous records.

## Infrastructure & Security Notes
- Serve all survey and feedback routes over **HTTPS** with database encryption at rest.
- Configure your reverse proxy (Nginx/Apache) to **omit or anonymize client IP addresses** in access logs for `/bunna/feedback*`.
- Run tests: `odoo-bin -c <odoo.conf> -d <db> -u custom_bunna_survey --test-tags /custom_bunna_survey:TestBunnaFeedback,/custom_bunna_survey:TestBunnaBrdFeatures --stop-after-init`.
