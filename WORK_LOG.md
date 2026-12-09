# Horizon work log

Append a dated entry after each completed work item in this repository. Record what changed, what was verified, and any remaining work.

## 2026-11-30

- Added the School Dashboard Assistant to the parent dashboard. Parents can type questions, ask follow-ups, or tap one of three suggestions below the input — School progress, Attendance, and Subjects to practice.
- Connected the assistant to Gemini on the server. Answers use records for the selected child and academic year. The chat endpoint checks parent access before sending a request. A live test with synthetic attendance data returned the expected 93% using Gemini 3.5 Flash-Lite, which became the default chat model.
- Moved the assistant directly below the child and academic year selectors, above the student profile. The card stays visible when enrollment records are unavailable and explains how to start chatting.
- Verified Django's system check, JavaScript syntax, chat routing, parent access checks, follow-up context, and template rendering with and without enrollment.
- Created this work log for future changes.

## 2026-12-08

- Investigated the parent dashboard assistant with a synthetic attendance question and the `GEMINI_API_KEY` loaded from `.env`. Gemini rejected the request with HTTP `400 INVALID_ARGUMENT` and reason `API_KEY_INVALID`. The dashboard returns HTTP `503` with a generic message when this happens.
- Remaining work is to revoke the exposed credential, configure a new Gemini API key, and restart Django so it loads the replacement.
