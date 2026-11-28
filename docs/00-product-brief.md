I'm building a project called SupportOps: a multi-tenant AI customer-support
platform, here is the full idea.

THE PROBLEM
Support teams spend most of their time on the same things:

- Repetitive questions ("What's your return policy?", "Where is my order?").
- Hunting for answers scattered across policy PDFs, FAQs and manuals.
- Simple actions (look up an order, create a ticket, process a small refund)
that still need a person switching between several tools.
- Slow responses, with customers waiting in a queue for answers that are
already written down somewhere.
Ordinary chatbots don't fix this. They give generic answers, make things up, or
can only talk and can't do anything.

WHAT IT IS
A business uploads its own documents (FAQs, policies, manuals) and connects its
orders and tickets data. Its customers chat with an AI that:

- answers from the company's own documents, with citations to the source;
- looks up real account data (for example, the status of a specific order);
- takes simple actions: creates a ticket, requests a refund, escalates to a human;
- pauses before anything risky (like a refund) until a human admin approves it.
It is multi-tenant: one deployment serves several companies, each with its own
documents and data kept completely separate (like Intercom or Zendesk).

WHO IT'S FOR

- Admin / support manager: uploads documents, approves or rejects risky actions,
monitors conversations, cost and answer quality.
- End customer: gets answers and simple actions without waiting for an agent.
Fits e-commerce, SaaS, banks/telecoms/insurers, and any business with many
customers and lots of documentation.

CORE USER FLOWS

1. Admin sets up the knowledge base: uploads documents and sees each one's
status (queued, processing, indexed, failed).
2. Customer asks a policy question: gets a streamed answer with citations. If the
documents don't contain the answer, it says so and offers a human instead of
inventing something.
3. Customer asks about their own order: the AI looks up the real order status,
seeing only that company's and that customer's data.
4. Customer requests a refund: the AI collects details and checks the refund
rules, then pauses. The admin approves or rejects in a dashboard, the
conversation resumes, and the customer is told the outcome. The AI can never
move money by itself, and every step is logged.
5. Complaint or hard case: escalated to a human with a ticket containing the
full conversation.
6. Admin monitors: conversations, tool calls, pending approvals, cost and response
time, and quality scores.
7. Quality is measured: a fixed test set (questions with known correct sources,
action scenarios, attack attempts) is run whenever something changes, so
improvements are measured and regressions are caught.

MUST-HAVE FEATURES

- Accounts with admin and customer roles; strict separation between companies,
verified by an automated test.
- Streaming chat with suggested-question buttons.
- Document upload (PDF, Markdown, web pages) with background processing and status.
- Accurate, cited answers from the documents, and an honest "I don't know".
- A conversation workflow that works out what the customer needs (question, order
issue, refund, complaint) and routes it to the right handler, can pause and
resume, and can hand off to a human.
- Tools for order lookup, listing orders, creating tickets, requesting refunds
and escalating.
- Human approval for risky actions, enforced by rules in code and not only by the
AI's instructions.
- A basic admin dashboard: conversations, tool-call log, approvals queue, cost and
response time.
- Safety basics: resisting prompt-injection attacks (in messages and in uploaded
documents), masking personal data, checking the AI's output, and rate limiting.
- Evaluation with published numbers: retrieval quality, answer faithfulness,
correct tool use and approvals, and how many attacks were blocked.

NICE-TO-HAVE FEATURES

- Reuse answers to near-identical questions to save cost and time.
- Send easy questions to a cheaper model and hard ones to a stronger one.
- Remember customer preferences across conversations.
- A richer dashboard (charts, filters, per-company usage) and a trace viewer.
- Auto-approve very small refunds under an admin-defined policy.
- A self-check step before the AI sends an answer.
- More channels (email, WhatsApp) and more languages.

DEMO BUSINESS
To make the demo easy for anyone to understand, I'm using a fictional online
clothing and sneaker store ("Veloura Outfitters") with returns, shipping and size
policies and about 30 sample orders. A tiny second fictional company (a
project-management app) exists only to prove that one company can never see
another's data. The demo is public with one-click login, strict usage limits, no
uploads for visitors, and mock refunds that never move real money.

NOT GOALS
Real payments or refunds, voice, enterprise features (SSO, billing, compliance
certification), model fine-tuning, and serving large numbers of simultaneous users.
This is a portfolio demo.

WHY I'M BUILDING IT
I'm a fourth-year student and a fresher aiming for AI engineer, GenAI engineer and
agentic AI roles. I want a deep, end-to-end, production-style project that shows
how a real AI system is built (grounded answers, tool use, human oversight,
safety, and measured quality) and that I can fully explain in an interview.
Everything has to be free to build and run.