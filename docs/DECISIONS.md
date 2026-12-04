# SwimBuddz Product & Architecture Decision Log (`DECISIONS.md`)

> **MANDATORY FOR ALL AI AGENTS (ChatGPT / Codex, Claude, Gemini / Antigravity, Cursor, Copilot):**
> 1. **Read Before Changing Behavior:** Every decision below (`ADR-001` through `ADR-016`) was reached after thorough product, operational, financial, and architectural deliberation across our GitHub history. **Do NOT revert, bypass, or "simplify" these rules** when fixing bugs or building features.
> 2. **Always Document New Decisions ("Deliberate → Document → Code"):** Whenever you and the owner deliberate on a product flow, pricing rule, accounting boundary, curriculum model, or architecture choice, **you MUST record or update the decision and its rationale ("Why") here and in the relevant domain doc in the same session/PR.**
> 3. **Superseding a Decision:** Only change an existing decision if the owner explicitly instructs you to supersede it. When superseding, document why the old rule was replaced rather than silently deleting context.

---

## ADR-001: Independent Annual Membership vs. Participation Programmes (Club & Academy)
- **Status:** Settled & Enforced (Sep–Oct 2026, PRs `#297`, `#31`)
- **Context & Why:**
  - Early versions modeled `community -> club -> academy` as a single hierarchical rank (`membership_tier`). In reality, a swimmer can be an active Annual SwimBuddz Member (`community`, ₦20,000/year) while participating in **Academy**, **Club**, both, or neither. Treating them as a single rank caused Academy enrollment to overwrite Club status and vice versa, and broke quarterly reporting when `primary_tier` drifted from actual enrollments.
- **Decision & Non-Negotiable Invariants:**
  - **Annual Membership (`community`)** is the base community/access layer (`community_paid_until`).
  - **Club** and **Academy** are independent dated participation programmes.
  - Admin member views (`/admin/members`), member billing (`/account/billing`), and quarterly reports project **Annual Membership**, **Club programme status** (from dated location-specific `ClubEnrollment` rows), and **Academy programme status** independently via `build_membership_status_summary`.
  - Never treat Academy and Club as mutually exclusive ranks or infer active Club placement solely from legacy `primary_tier` strings.
  - **Included Annual Membership Bundling (`membership_policy = 'included'`):**
    - Cohorts configured with `membership_policy = 'included'` (such as Beginner Freestyle and Accelerated Swimming Programme) bundle a 12-month Annual Community Membership (`community_paid_until`) upon tuition settlement.
    - Couple packages (e.g., Chiamaka & Tuyo) entitle both registered partners to the cohort's `included` Annual Community Membership equally, maintaining aligned annual membership coverage even across cohort transfer rectifications.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/services/members_service/services/membership_status.py`
  - `swimbuddz-backend/docs/CLUB_ONBOARDING_GUEST_PASSES_AND_CHARGES.md`
  - `docs/community/TIER_BOUNDARY_POLICY.md`

---

## ADR-002: Negotiated Commercial Terms vs. Promotional Discounts (Academy, Club & Sessions)
- **Status:** Settled & Enforced (Oct 2026, PRs `#334`, `#366`, `#370`, `#382`, `#137`, `#142`, `#155`)
- **Context & Why:**
  - Some swimmers negotiate custom tuition totals or custom installment splits (e.g., ₦100,000 instead of ₦170,000, or a 3-part ₦45k/₦45k/₦35k split on a ₦165k cohort) or a temporary agreed per-session Club rate (e.g., ₦10,000 instead of ₦15,000 on a transition-per-session enrollment).
  - Using promotional discount codes or editing the cohort/session public price corrupts financial reporting, leaks private arrangements, or misstates list vs. contracted revenue.
- **Decision & Non-Negotiable Invariants:**
  - **Academy (`AcademyCommercialAdjustment`):**
    - The student registers, completes onboarding, and creates their cohort enrollment (`pending_approval`) first—**before** paying.
    - Admin opens `/admin/academy/enrollments/[id]` → **Negotiated tuition terms** (`AcademyCommercialTerms.tsx`) and records the agreed total + explicit installment schedule + audit reason (`POST /api/v1/academy/admin/enrollments/{id}/commercial-terms`).
    - Custom installment counts cannot exceed the cohort's configured `installment_count` (increase the cohort's `installment_count` first if needed).
    - Once any tuition payment has been recorded on an enrollment, pre-payment commercial terms are locked (`409 Conflict`).
  - **Club (`ClubCommercialAdjustment`):**
    - Belongs strictly to a **dated `transition_per_session` `ClubEnrollment`** within an explicit validity window (`valid_from` to `valid_until`), never to the member's global identity or public session catalogue.
    - Applies only to new, regular `plan_included` Club practice quotes inside that window. Separately paid add-on swims (`paid_addon`, where all Club members pay), visitor swims (`club_visit`), and already-settled bookings are never repriced by enrollment commercial terms.
  - **Session Extra / Walk-in Price Overrides:**
    - When an admin overrides a session booking fee, the backend validates against the authoritative standard rate, snapshots both `standard_fee_kobo` and `agreed_fee_kobo` on the booking, uses the agreed fee in rosters and confirmation emails, and requires an explicit audit justification.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/CLUB_COMMERCIAL_TERMS_AND_FINANCE.md`
  - `swimbuddz-backend/docs/ACADEMY_ADMIN_COMMERCIAL_TERMS_RUNBOOK.md`
  - `swimbuddz-backend/services/academy_service/routers/enrollments/commercial_terms.py`
  - `swimbuddz-backend/services/members_service/routers/club_commercial_terms.py`

---

## ADR-003: Stage-First Bank Transfer Receipts, Untrusted OCR Hints & Pooled Receipt Allocations
- **Status:** Settled & Enforced (Oct 2026, PRs `#310`, `#312`, `#314`, `#317`, `#383`, `#391`, `#46`, `#47`, `#49`, `#51`, `#156`, `#166`)
- **Context & Why:**
  - Swimmers frequently pay by direct bank transfer (sometimes before creating a checkout, during walk-in attendance, or sending one combined transfer for a couple/multiple items). Previously, conflating "receipt uploaded" with "payment settled" risked granting entitlements on unverified screenshots or double-counting one bank transfer across two enrollments.
- **Decision & Non-Negotiable Invariants:**
  - **Uploading a receipt never settles a payment:** Both customer receipt uploads (`/checkout` or private transfer link) and admin walk-in/offline evidence staging (`stage-bank-evidence` in Attendance or Payments) place the payment/booking into `pending_review` (`proof_submitted`) without collecting or settling payment.
  - **OCR hints are untrusted:** Best-effort OCR extracted from image/PDF receipts is displayed to admins as review hints only and **never** auto-approves settlement.
  - **Verified settlement requires bank credit confirmation:** Only an admin confirming actual bank credit and recording the unique external bank reference settles the payment (`PAID`) and triggers entitlement fulfillment + ledger posting. Idempotent admin retries require a matching settlement reference.
  - **Shared / Pooled Bank Receipts (`AcademyBankReceipt` + `AcademyReceiptAllocation`):**
    - One external bank transfer is registered **once** in `payments_service` (posting a single cash-in ledger entry), including retroactive adoption of already-verified transfer receipts.
    - Individual swimmer portions are reserved and applied via `AcademyReceiptAllocation` → `AcademyFinancialCredit` in `academy_service` without posting duplicate revenue.
  - **Official Bank Transfer Receiving Account (`BANK_TRANSFER_ACCOUNT`):**
    - The official corporate account displayed across the app (Checkout, Member Billing, Session Sign-in, Private Transfer links) is **Stanbic IBTC, Account Name: SWIMBUDDZ LIMITED, Account Number: 0079760600** (historically Moniepoint MFB, `6567710856`).
    - Frontend imports `BANK_TRANSFER_ACCOUNT` from `@/lib/bank-transfer` to guarantee single-source-of-truth display across all payment touchpoints.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/MANUAL_PAYMENT_RECORDING.md`
  - `swimbuddz-backend/docs/ACADEMY_BANK_RECEIPT_RECONCILIATION_RUNBOOK.md`
  - `swimbuddz-backend/docs/SESSION_EXTRA_CLASSES_AND_PAYMENT_RECONCILIATION.md`
  - `swimbuddz-backend/docs/academy/ACADEMY_TRANSFER_PAID_RECEIPT_RUNBOOK.md`

---

## ADR-004: Academy Attendance Defaults, Per-Student Session Participation & Class Consumption
- **Status:** Settled & Enforced (Oct 2026, PRs `#350`, `#372`, `#374`, `#375`, `#378`, `#380`, `#386`, `#396`, `#99`, `#144`, `#151`, `#159`, `#175`, `#177`)
- **Context & Why:**
  - Requiring coaches to manually tick every enrolled Academy student as `Present` for every regular class caused missing attendance records, breaking media access, progress tracking, and class-balance calculations.
  - Furthermore, a single physical pool session can have Student A attending on their prepaid 12-class package (`prepaid`) while Student B attends the exact same physical session as a paid extra class (`paid_extra`). Creating two duplicate sessions for the same pool and time fragmented rosters, media vaults, and capacity.
- **Decision & Non-Negotiable Invariants:**
  - **Regular Included Classes (`cohort_fee_mode = included`):**
    - Enrolled, cleared Academy students default to **`Present`** once a started class is reconciled by the Attendance worker (`reconcile_academy_defaults`).
    - Coaches, admins, and students (via **Update my Academy attendance** on their class card before class ends) record exceptions (`Absent`, `Excused`, `Late`).
    - Existing saved exceptions (`Absent`, `Excused`, `Late`, `Cancelled`) **always win** and are never overwritten by the worker.
  - **Class Balance Consumption (`AcademyClassPlan` & `AcademyClassAllocation`):**
    - `Excused` absences (≥24h notice) and `Cancelled` classes do **not** consume a student's class entitlement. Chargeable `Absent` (no-show / short notice) and `Present`/`Late` consume class usage once verified.
    - Historical class consumption requires a verified opening balance cutoff (`opening_consumed` / cutoff timestamp); never silently default existing paid learners to zero previous classes or 12 free new classes.
  - **Per-Student Session Participation on One Physical Session (`ACADEMY_PER_STUDENT_SESSION_PARTICIPATION.md`):**
    - **Never create two sessions** for the same physical cohort class. Create one Session and classify each learner's participation (`prepaid` vs. `paid_extra`) via `AcademyClassAllocation`.
    - For `paid_extra` classes, do not auto-populate unscheduled cohort members as Present; however, each confirmed booked participant defaults to `Present` on the attendance roster unless marked otherwise.
    - Visiting non-cohort members at an Academy session are priced as guests; enrolled cohort learners are blocked from bypassing class entitlement classification via generic member walk-in forms.
    - **Cohort Roster Attendance & Member Self-Service PDF Export:** Enrolled Academy cohort students display "Included in tuition" on session attendance rosters and their status dropdown (`Present`, `Absent`, `Excused`, `Late`) is always editable by coaches/admins regardless of whether an individual drop-in booking row exists. Members can download an official branded PDF attendance record from `/account/attendance/history` at any time.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/ACADEMY_ATTENDANCE_DEFAULTS.md`
  - `swimbuddz-backend/docs/ACADEMY_ATTENDANCE_CLASS_ACCOUNTING_RUNBOOK.md`
  - `swimbuddz-backend/docs/design/ACADEMY_PER_STUDENT_SESSION_PARTICIPATION.md`
  - `swimbuddz-backend/docs/academy/MISSED_CLASS_POLICY.md`

---

## ADR-005: Location-First Club Onboarding, Readiness Assessment Gate & Mobility
- **Status:** Settled & Enforced (Sep–Oct 2026, PRs `#254`, `#255`, `#288`, `#327`, `#8`, `#22`, `#62`)
- **Context & Why:**
  - Club sessions require water safety (25m continuous swim + 30s treading water). Allowing swimmers to pay for a Club quarter before readiness verification created refund/transfer overhead when a swimmer actually needed Academy first.
- **Decision & Non-Negotiable Invariants:**
  - **Readiness Gate Before Checkout:** Prospective Club members complete the 5-question safety pre-assessment (`/upgrade/club/readiness`), select their area, pool location (e.g., Yaba, VI, Ago), and quarter (`/upgrade/club/plan`), and submit a `ClubApplication`.
  - They then choose **Video assessment** (25m continuous swim clip + 30s tread clip, with persistent choice and resumable replacement uploads) or **Short in-pool assessment** (`/upgrade/club/assessment/[applicationId]`).
  - **Checkout is locked** until an admin/coach reviews the application in `/admin/club-applications`, marks the swimmer `club_ready` (or `club_ready_modified`), and enables their approved payment mode (`quarterly_prepaid` and/or `transition_per_session`).
  - **Cross-Location Mobility:** Visiting another Club location resolves as `club_visit` at the host session's rate without changing the swimmer's home Club or Pod. Permanent home-Club moves use the audited Admin Location Transfer flow (`ClubEnrollmentTransfer`, `/api/v1/clubs/admin/enrollments/{id}/location-transfer`).
  - **Onboarding Continuity & Multi-Programme Discovery:**
    - Swimmers registering via social channels (e.g., Instagram) often select basic Annual Membership (`community`) during initial account creation.
    - To prevent registration dead ends, the onboarding review summary (`ReviewStep.tsx`) presents explicit secondary discovery cards ("Join Weekly Club — Start Application →" and "Learn in Academy — Browse Cohorts →") so users can immediately continue to Club readiness assessment or Academy intake without hunting through menus.
  - **Standardized Reviewer Notification Layout:**
    - Operational alerts sent to reviewers (`CLUB_REVIEW_NOTIFICATION_EMAILS`, e.g., `contactugodaniels@gmail.com`) when a swimmer submits a readiness form, in-person assessment request, or video clips use the official branded SwimBuddz layout (`wrap_html`, cyan gradient header, applicant detail box, and direct admin action button).
    - As a safety net, `deliver_operational_emails` automatically wraps any operational email missing an explicit `html_body` into the branded layout before dispatching via the email provider.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/CLUB_ONBOARDING_ACCESS_AND_OPERATIONS.md`
  - `swimbuddz-backend/docs/CLUB_MOBILITY_AND_TRANSFERS_RUNBOOK.md`
  - `swimbuddz-backend/docs/CLUB_LOCATION_MOBILITY.md`

---

## ADR-006: Unified Session Participant Admission, Capacity & Guest Waiver Gate, and Consolidated Settlement
- **Status:** Settled & Enforced (Oct 2026, PRs `#283`, `#286`, `#371`, `#376`, `#394`, `#15`, `#20`, `#148`, `#149`)
- **Context & Why:**
  - Fragmented walk-in forms across Academy, Club, Community, and Guests caused capacity overbooking, skipped guest waivers, and prevented members from settling multiple retrospective session/guest balances in one payment. Additionally, 5-digit random payment references caused `UniqueViolation` collisions with historical checkouts.
- **Decision & Non-Negotiable Invariants:**
  - **Unified Participant Entry:** Admin Attendance uses a single participant manager covering Academy, Member, and Guest walk-in routes, prefilling the authoritative server admission quote (`member-admission-preview`) before recording.
  - **Capacity & Guest Waiver Gate:** Direct guest walk-ins count toward session seat capacity alongside member bookings and guest passes (without double-counting). Unregistered walk-in guests are distinguished as recorded visitors pending waiver completion before attendance admission.
  - **Consolidated Retrospective Settlement:** Retrospective unpaid session and guest balances can be settled together in a single checkout (`SESSION_SETTLEMENT_OPERATIONS_RUNBOOK.md`).
  - **Collision-Safe Payment References:** `Payment.generate_reference` uses UUID4 entropy (preserving existing historical references) so new checkouts never collide with historical failed/abandoned payment intents.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/SESSION_SETTLEMENT_OPERATIONS_RUNBOOK.md`
  - `swimbuddz-backend/docs/CLUB_ONBOARDING_GUEST_PASSES_AND_CHARGES.md`

---

## ADR-007: Payment Settlement Invariants, Server-Owned Pricing & Bubbles Wallet Holds
- **Status:** Settled & Enforced (Aug–Oct 2026, PRs `#328`, `#366`, `#63`, `#69`)
- **Context & Why:**
  - Client-calculated totals, unheld mixed Bubbles + Paystack checkouts, and late webhook callbacks on cancelled/started sessions risked undercharging or overbooking.
- **Decision & Non-Negotiable Invariants:**
  - **Server-Owned Pricing (`PAYMENT_SETTLEMENT_INVARIANTS.md`):** The domain service that owns a product owns its unit price; client-supplied totals are stale-price checks only and never determine the amount charged.
  - **Reserve Before Charge:** Capacity-limited sessions reserve seats with a finite TTL before initializing external checkout. Delayed paid callbacks on cancelled or already-started sessions fail closed for operational review/refund.
  - **Bubbles Exchange Rate & Wallet Holds:** `1 Bubble = ₦100` exact (never rounded). Mixed Bubbles + Paystack checkouts place a wallet hold for at most `floor(amount / ₦100)` whole Bubbles before provider initialization and capture only after provider success. Wallet-only direct charges are allowed only when the amount is an exact multiple of ₦100.
  - **Learner Payment Links & Installment Dropout Recovery:** Admins can copy a learner-specific checkout link (`academyPaymentPath`), which requires the learner to sign in and fetches a live server quote (admins never impersonate or charge the learner's card). Enrollments in `dropout_pending` can cure missed installments via checkout without reopening confirmed dropouts.
  - **Academy Installment Month-Boundary Grace Floor (Dec 2026):** `build_schedule()` anchors weekly installment due dates to `monday_00_wat`, while the July 2026 grace rule (`installment_access_cutoff`) grants grace through the 1st of the month after `due_at` and suspends access from `00:00 WAT` on the 2nd. When a learner enrolls or a cohort starts in the first week of a new month whose Monday fell in the previous month (e.g. enrolling Wed Dec 2 or starting Sat Dec 5 anchors to Mon Nov 30), evaluating the cutoff purely from `due_at` produced Dec 2 `00:00 WAT` — marking installment #1 `MISSED` and suspending access on the day of enrollment or before Week 1 started. `installment_access_cutoff(due_at, min_anchor=enrollment_cutoff_floor(cohort_start, enrolled_at))` therefore evaluates the month-boundary from `max(due_at, cohort_start, enrolled_at)` so weekly Monday cadence is preserved while an installment's grace cutoff can never fall before the month after enrollment/cohort start (and `mark_overdue_installments` auto-repairs any premature `MISSED` rows).
  - **Open Booking Payment Resumption & Instant Unpaid Switch (`GET /payments/bookings/{booking_id}/open-payment`, `POST .../switch`):** Single-session bookings allow at most one open payable attempt at a time (`existing_booking_attempt`). When a member backs out of an in-flight `PENDING` Paystack popup without completing payment (e.g. mobile Browser Back skipping the callback URL), `/account/billing/sessions/[bookingId]` surfaces the locked attempt's exact options with **Resume online payment** and **Switch payment method or Bubbles**. Clicking Switch verifies live with Paystack under the booking lock: if unpaid (`abandoned`/`failed`), it transitions the old link to `FAILED` immediately and releases any Bubbles hold so the member can switch to Bubbles/transfer without waiting for the 2-minute background worker; if Paystack already succeeded, it marks paid and fulfills rather than risking double-payment. Manual bank transfers (`PENDING`/`PENDING_REVIEW`) and combined `session_bundle` links remain protected against self-service cancellation.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/architecture/PAYMENT_SETTLEMENT_INVARIANTS.md`
  - `swimbuddz-backend/docs/ACADEMY_PAYMENT_RECOVERY_RUNBOOK.md`
  - `swimbuddz-frontend/src/lib/academy/paymentEligibility.ts`

---

## ADR-008: Double-Entry Ledger Service (`ledger_service`) & Financial Obligations Aggregator
- **Status:** Settled & Enforced (May–Oct 2026, PRs `#199`, `#332`, `#69`, `#71`)
- **Context & Why:**
  - Operational payment tables alone are not an audit-grade accounting system, and member billing previously made scattered requests that flashed empty states while loading.
- **Decision & Non-Negotiable Invariants:**
  - **Immutable Double-Entry Ledger (`ledger_service`):** Multi-tenant, FIRS-ready double-entry ledger receiving idempotent event emitters from `payments`, `wallet`, `store`, `academy`, and `sessions`. Ledger entries are immutable; corrections use reversing/adjusting journal entries.
  - **Reviewed store preorder correction (12 Nov 2026):** Correcting an unsettled preorder to a more expensive SKU preserves the original frozen payment and receipt, creates a separate payment for the server-priced difference, and audits the item/supplier snapshots and revised order total. A reconciliation hold prevents either partial receipt from fulfilling the whole order. Only after both payments are independently bank-verified and their sum equals the corrected order total may the primary payment's fulfillment be replayed. The scoped operator repair is not a general exchange/refund API, never rewrites posted journals, and never posts the revised full total as an additional cash receipt.
  - **Reviewed Bubble settlement reallocation (16 Nov 2026):** A bank-free session payment settled entirely with Bubbles may be reversed only after an operator validates the original debit, refund, booking and wallet audit. Preserve the original paid receipt, prices and wallet transaction; add a linked refund and a new debit for the correct swim, reopen the original booking debt, and prohibit replay of its reversed settlement. A private admin review marker plus exact zero-cash/full-Bubbles proof allows a replacement checkout; member-supplied metadata alone never does. Post missing and correcting journals idempotently without inventing cash or changing posted entries. The Amara repair is a scoped maintenance transaction, not a general refund endpoint.
  - **Store service isolation and Finance authorization (19 Nov 2026):** Store procurement approvals remain Finance Owner-only with independent approval. The Store container must start without importing Ledger service code or models. It checks the authenticated caller through Ledger’s existing `/admin/finance/users/me` HTTP endpoint, forwarding that caller’s bearer token; missing authority or an unavailable Finance service denies the protected action without blocking public catalogue startup. Application admin and procurement grants never substitute for Finance Owner authority. Regression checks import Store with Ledger packages unavailable.
  - **Ledger startup isolation (20 Nov 2026 — superseded by ADR-023 for Finance Intelligence):** The isolated Ledger image must start without Academy, Members, Payments or Store packages. Originally Finance Intelligence queried shared operational tables directly from `ledger_service` via raw SQL; `ADR-023` supersedes that projection by moving cross-business Finance Intelligence out of `ledger_service` into `gateway_service` + service-owned internal endpoints so `ledger_service` has **zero** cross-service Python imports and **zero** non-ledger SQL dependencies.
  - **Reviewed stocked catalogue and Fatima handover reconciliation (24 Nov 2026):** The owner requested Stocked sourcing for the eight products with thirteen previously purchased colour/size variants and confirmed five units remaining per purchased variant after Fatima collected both items. Record this as an audited, scoped inventory-count correction: establish five units for each purchased variant, temporarily include the two collected units, and reserve those units against Fatima’s verified paid order before its normal Picked Up transition consumes them. Preserve original preorder order-line snapshots, all prices, bank receipts and payment journals; do not reinterpret old completed orders or restock again on retries. Unpurchased variants retain their counts. Acquisition costs remain unknown/unvalued until supported procurement evidence and independent valuation approval; retail prices are never acquisition costs. This reviewed repair replaces the unmerged draft preorder bypass; no global preorder fulfilment bypass is deployed.
  - **Member Financial Obligations Aggregator:** `/account/billing` aggregates obligations across Annual Membership, Club, Academy installments, and unpaid session/guest balances into a single trust-first overview, preserving loading states so active enrollments are never misreported as empty.
- **Canonical Docs & Code:**
  - `docs/design/LEDGER_SERVICE_DESIGN.md`
  - `docs/guides/FINANCE_SYSTEM_GUIDE.md`
  - `swimbuddz-backend/docs/ADMIN_FINANCE_RECONCILIATION_GUIDE.md`

---

## ADR-009: Academy Knowledge Quizzes, Milestone Evidence & Coach/Admin Review Overrides
- **Status:** Settled & Enforced (May–Oct 2026, PRs `#174`, `#367`, `#368`, `#2`, `#138`, `#139`)
- **Context & Why:**
  - Academy progression needed structured theory/water-safety knowledge checks alongside practical pool milestones, coach-uploaded evidence support, mandatory rejection feedback, and a way for admins (or AI) to override a coach's milestone review without erasing the coach's original attribution.
- **Decision & Non-Negotiable Invariants:**
  - **Reusable Quizzes & Frozen Cohort Snapshots (`AcademyQuiz` → `AcademyQuizAssignment` → `AcademyQuizAttempt`):**
    - Quizzes are authored at the curriculum/program level (`AcademyQuiz`) and assigned to specific cohort weeks during cohort creation or editing (`AcademyQuizAssignment`).
    - Assigning a quiz freezes `questions_snapshot`, `title_snapshot`, and `quiz_version` on the assignment so future edits to the master quiz never corrupt historical student attempts (`AcademyQuizAttempt`).
  - **Milestone Evidence & Mandatory Rejection Feedback:**
    - Video/image evidence is tagged with enrollment and milestone context; video is not universally forced on milestones whose `required_evidence` does not require it; coaches can upload coach-recorded evidence directly.
    - Rejecting a milestone claim requires mandatory coach feedback across all review surfaces.
    - **Transactional Milestone Review Notifications:** Whenever a coach or admin approves or rejects a milestone claim, the learner receives an immediate transactional email notification (`milestone_approved` with celebratory copy, score, and link to dashboard; or `milestone_rejected` highlighting coach technique feedback and next practice steps).
    - **Milestone Evidence & Review Video Access Boundaries (`_require_original_access`):** Milestone completion evidence (`milestone_evidence`) and Club assessment videos (`club_assessment_video`) are private assets viewable by the uploader (student/applicant), coaches (who evaluate technique and review milestones), and admins. Unauthenticated users and unrelated members are denied access (404). For browser HTML5 video streaming (`/play`), an authenticated media lookup issues a media-ID-bound, HMAC-signed playback URL expiring within 15 minutes; knowing a media UUID alone must never authorize a presigned S3 redirect. Financial receipts (`payment_proof`) and uncropped originals (`presentation_original`) remain strictly restricted to the uploader and admins.
  - **Admin Override Preserves Original Coach Attribution (`MilestoneReviewEvent`):**
    - `StudentProgress.reviewed_by_coach_id` records the **original** reviewer and is never overwritten by subsequent admin overrides.
    - Admin overrides (`POST /api/v1/academy/admin/progress/override`) append an `OVERRIDE_COACH` event with a required `override_reason` and `override_of_event_id` chain.
    - Every admin list/view/download of student milestone media is logged in `media_audit_logs` per item accessed (`ACADEMY_ADMIN_CONTROLS_DESIGN.md`).
- **Canonical Docs & Code:**
  - `docs/design/ACADEMY_ADMIN_CONTROLS_DESIGN.md`
  - `swimbuddz-backend/services/academy_service/models/quizzes.py`
  - `swimbuddz-backend/services/academy_service/models/progress.py`

---

## ADR-010: Modular Academy Curriculum, Versioned Catalog & Evidence-Backed Competency Passport (V2)
- **Status:** Settled & Enforced — V2 Implementation Contract Accepted (Nov 2026; PRs `#424`, `#442`, `#445`, `#446`, `#461`, `#463`, `#467`, `#217`, `#220`, `#222`, `#234`, `#236`, `#240`, plus Phase 5B Default-OFF Feature-Flagged Graduation Consumer & Stroke Lab TI Drill Bridge). Supersedes the V1 schema/auto-backfill clauses of `ACADEMY_INDEPENDENT_CURRICULUM_AND_DRILLS_DESIGN.md` while preserving its pedagogical pathway taxonomy and TI coaching goals.
- **Context & Why:**
  - Selling only a monolithic 12-week Beginner-to-50m course forced swimmers with partial skills to repeat basics and limited entry points to three intakes a year. Conversely, an unguided à-la-carte lesson menu causes choice overload and lets learners skip water safety.
  - The earlier V1 draft (`ACADEMY_INDEPENDENT_CURRICULUM_AND_DRILLS_DESIGN.md`) proposed mutating legacy `milestones.program_id` to nullable, attaching mutable milestone rows via `program_milestones`/`cohort_milestones`, and auto-backfilling a mutable `learner_milestone_credits` table from historical `student_progress` rows. Review showed two fatal risks in V1: (1) editing a rubric later would silently alter historical cohort/graduate standards, and (2) auto-backfilling legacy `student_progress` rows of uneven rigor or missing video evidence would inflate trust in portable safety credentials.
- **Decision & Non-Negotiable Invariants:**
  - **Sell Outcomes/Pathways, Deliver Competency-Gated Modules:** Customers buy clear outcome pathways (e.g., *Beginner-to-50m Freestyle*, *Water-Safe Starter*, *Breaststroke Pathway*) composed of stackable Foundation (`F1–F4`), Stroke (`S1–S4`), and Deep-Water/Distance (`A1–A2`) modules. Commercial terms, attendance, and class balances remain strictly separate from competency mastery (`ADR-002`, `ADR-004`).
  - **Assessment Grants Prerequisite Credit (Evidence-Backed Only):** Diagnostic clinics and prior assessments can grant recognized prerequisite credit so learners enter at the right module boundary without repeating verified basics—**never** as automatic trust inflation from unreviewed legacy records, class attendance, or theory quizzes alone.
  - **Group Intake Realities vs. Private Coaching Demand Indicators:**
    - All standard Academy seasonal intakes operate as small-group cohort classes (4–6 students per coach).
    - The onboarding readiness questionnaire (`AcademyDetailsStep.tsx`) collects format preferences (group vs. private 1-on-1). To avoid misleading new registrants into expecting private 1-on-1 classes at standard group tuition, the form clearly disclaims that all cohort intakes are group-based, and that 1-on-1 indicators are recorded for personalized recommendations and future private coaching demand.
  - **Versioned Independent Curriculum Catalog (Additive Sidecar — `ACADEMY_COMPETENCY_ARCHITECTURE_V2.md`):**
    - Five independent catalog entities separate stable identity (`code`, `title`, `is_retired`) from immutable published versions (`state IN ('draft','published')`, `published_at`): `AcademyMilestoneDefinition`/`Version`, `AcademyDrill`/`Version` (with one `primary_focal_cue` aligned to `ADR-013`), `AcademyLessonBlueprint`/`Version`, `AcademyKnowledgeQuiz`/`Version`, and `AcademyModule`/`Version`, linked via typed join tables (`academy_lesson_drills`, `academy_module_lessons`, `academy_module_milestones`, `academy_module_quizzes`, `academy_milestone_skills`, `academy_drill_skills`).
    - Draft versions may be edited in place and composed (`PATCH` / draft-only join edits); once `published`, versions are immutable. New changes require publishing version `N+1`.
    - **Publish-Time Milestone Contract:** Publishing an `AcademyMilestoneVersion` fails closed unless `rubric_json.criteria` is a non-empty list of unique non-empty criterion codes/strings, any `assessment_context_json.validity_days` is a positive integer, and every `safety_gate = true` milestone defines a positive `validity_days` recheck interval.
  - **Deterministic Cohort Requirements & Immutable Frozen Snapshots:**
    - Programs assemble published modules (`AcademyProgramModule`) and optional direct milestones (`AcademyProgramMilestoneAssignment`); cohorts may add audited overrides (`AcademyCohortMilestoneAssignment` with mandatory `override_reason`) before freezing, and may never remove or downgrade a `safety_gate` milestone.
    - `build_cohort_requirements` resolves modules + program assignments + cohort additions deterministically (failing closed on unpublished or conflicting versions of the same canonical milestone). Freezing persists an append-only `AcademyCohortRequirementsSnapshot` protected by a SHA-256 checksum and a Postgres `BEFORE UPDATE OR DELETE` trigger (`guard_academy_requirements_snapshot`). Pre-freeze edits/removals are allowed; post-freeze snapshots are immutable.
  - **Append-Only Evidence-Backed Competency Verification Ledger (`academy_competency_verifications` + `academy_competency_revocations`):**
    - Both ledger tables are protected by Postgres `BEFORE UPDATE OR DELETE` triggers (`guard_academy_competency_ledger`). Verifications are never edited in place; invalidations append an `AcademyCompetencyRevocation` with a substantive audit reason.
    - **No Automatic Legacy Backfill:** A historical `StudentProgress` achievement becomes a portable competency credit **only** after a human administrator (never `service_role` or AI) confirms equivalence against a frozen cohort V2 milestone standard, attests every published criterion in `criteria_passed`, provides a substantive `equivalence_reason`, and backend verification confirms the private video evidence exists (`HeadObject` via `media_service` `/internal/media/alumni-evidence/{id}`), belongs to the original claimant/coach uploader, and has not changed since approval.
    - One source review event (`source_review_event_id`) can issue at most one credential. Validity/expiry anchors to the **original assessment date** (`review.created_at`), never the later administrative import date.
    - Read projections (`/competencies/me`, `/competencies/admin/members/{member_auth_id}`) dynamically check revocations, expiry, and whether the underlying source `StudentProgress` / latest review decision remains `ACHIEVED` with unchanged evidence — failing closed to `recheck_required` if overridden or missing, and surfacing `revoked` when all supporting verifications have been withdrawn.
    - **Native V2 Assessment Write Paths (`source_type IN ('legacy_promotion', 'cohort_v2', 'diagnostic_assessment')`):**
      - `cohort_v2` (`POST /competencies/coach/assess-cohort`): An assigned cohort coach (`require_coach_for_cohort`) or human admin directly verifies an enrolled swimmer against one of the cohort's frozen V2 video/time-trial milestones, validating private S3 video (`linked_id = "{enrollment_id}:{milestone_version_id}"`), attesting every published rubric criterion, and recording substantive assessment notes (`>=20` chars).
      - `diagnostic_assessment` (`POST /competencies/admin/assess-diagnostic`): A human coach or admin verifies a swimmer during a pre-enrollment diagnostic clinic against any published video/time-trial V2 milestone (`linked_id = "diagnostic:{member_id}:{milestone_version_id}"`), issuing portable prerequisite credit before cohort enrollment.
      - `assessor_role IN ('coach', 'admin')`: `service_role` and AI remain strictly blocked (`403`) from issuing practical competency credentials.
      - Read projections evaluate `legacy_promotion` rows against source `StudentProgress` + latest review event, and evaluate primary `cohort_v2` / `diagnostic_assessment` rows directly against revocation + expiry (`verified` / `expired` / `revoked`).
    - **TI Remedial & Personalized Drill Prescriptions (`academy_milestone_remedial_drills` + `academy_student_drill_assignments`):**
      - Canonical milestones link to recommended TI remedial drills (resolved to latest published `AcademyDrillVersion` with 1 `primary_focal_cue` and steps) surfaced automatically on unverified milestones in the learner's V2 cohort learning plan (`GET /competencies/enrollments/{enrollment_id}/v2-plan`), alongside **Prior Credit** badges for competencies already verified in earlier cohorts or diagnostic clinics.
      - Coaches/admins (and future Stroke Lab AI recommendations) can prescribe version-pinned drills to an enrolled student or member with a personalized focal cue note and sets/distance prescription. Learners may mark their own assigned drills `practiced`; only coaches/admins may mark drills `mastered` or `archived`.
  - **Phase 5A — Controlled Dual-Read Graduation Parity & Club-Readiness Advisory Bridge (Read-Only, Zero Side Effects):**
    - **Graduation Dual-Read Parity (`GET /academy/competencies/admin/cohorts/{cohort_id}/graduation-parity`):** Computes a batched, zero-N+1 shadow comparison for every enrolled/graduated learner in a cohort comparing legacy eligibility (all program `Milestone` rows achieved in `StudentProgress`, matching `tasks/reporting.py`) against fail-closed V2 eligibility (every required milestone and `safety_gate` in the cohort's SHA-256-verified frozen `AcademyCohortRequirementsSnapshot` satisfied by a live, non-expired, non-revoked verification in `academy_competency_verifications`, recognizing prior/diagnostic credit without altering class balances). Classifies each learner as `aligned_eligible`, `aligned_ineligible`, `legacy_only_eligible`, `v2_only_eligible`, `no_frozen_snapshot`, or `snapshot_integrity_error`. Purely read-only: **never mutates `Enrollment.status`, `certificate_issued_at`, `certificate_code`, or legacy graduation/reward jobs.**
    - **Club-Readiness Competency Advisory (`GET /academy/competencies/admin/members/{member_auth_id}/club-readiness-advisory` & internal `GET /internal/academy/competencies/members/{member_auth_id}/club-readiness-advisory`):** Surfaces a swimmer's live, non-expired, non-revoked V2 safety-gate credentials and core Club readiness checklist (`MS-S1-FREE-25M`, `MS-A1-TREAD-60S`, `MS-F3-BACK-FLOAT-30S`, `MS-F1-SAFE-ENTRY`) plus any expired/revoked/recheck safety alerts directly in `/admin/club-applications` alongside uploaded videos. Strictly **advisory evidence (`advisory_only: true`, `human_approval_required: true`)**: per `ADR-005`, Club checkout remains locked until a human reviewer explicitly approves the `ClubApplication` (`club_ready` / `club_ready_modified`), and first-session live verification rules remain intact.
  - **Phase 5B — Feature-Flagged V2 Graduation Consumer & Stroke Lab TI Drill Bridge (Default-OFF Cutover Switch):**
    - **Explicit Operator-Gated Switch (`ACADEMY_V2_GRADUATION_MODE`, default `"legacy"`):** Supports three modes exposed read-only via `GET /academy/competencies/admin/graduation-mode`:
      - `"legacy"` *(default)*: Legacy milestone completion continues to govern certificate issuance (`tasks/reporting.py`) and PDF downloads (`routers/reports.py`) with zero behavior change.
      - `"shadow_log"`: Legacy continues to govern certificates while the daily certificate job also evaluates `compute_cohort_graduation_parity` in best-effort shadow mode to emit non-PII discrepancy telemetry.
      - `"v2_enforced"` *(explicit post-parity operator activation only)*: Both certificate issuance (`tasks/reporting.py`) and certificate PDF downloads (`routers/reports.py`) share a single authoritative evaluator (`evaluate_enrollment_certificate_eligibility`). For cohorts with a frozen `AcademyCohortRequirementsSnapshot`, eligibility fails closed on SHA-256 integrity error, requires live verified credentials for every required milestone and `safety_gate` (recognizing prior/diagnostic credit and revoking/suspending eligibility immediately on expiry or revocation), and requires passing all required cohort knowledge quizzes (`AcademyQuizAssignment.required = true`). Cohorts without a frozen snapshot safely preserve legacy milestone eligibility so historical cohorts never break.
    - **Stroke Lab AI → Academy V2 TI Drill Prescription Bridge (`POST /academy/competencies/me/drills/from-strokelab` & internal `POST /internal/academy/competencies/drills/prescribe-from-strokelab`):** Deterministically maps the six vetted Stroke Lab `academy_ref` TI drill identifiers (`academy:ti:superman-glide`, `academy:ti:one-goggle-breathing`, `academy:ti:zen-skate`, `academy:ti:shark-fin-recovery`, `academy:ti:patient-lead-hand`, `academy:ti:mail-slot-entry`) to canonical published `AcademyDrillVersion` records (`DRL-F4-SUPERMAN-GLIDE`, `DRL-S1-ONE-GOGGLE-BREATH`, `DRL-S1-TI-SKATE`, `DRL-S1-SHARK-FIN-RECOVERY`, `DRL-S1-6-KICK-SWITCH`, `DRL-S1-MAIL-SLOT-ENTRY`) seeded in `scripts/seed/academy_curriculum_v2.py`. Creates idempotent `AcademyStudentDrillAssignment` rows with `assigned_by_role = "strokelab_ai"` linked to the member's active enrollment (when present) so both swimmer (`/account/academy/passport`) and assigned coach (`/coach/students/[enrollmentId]`) see the single TI focal cue—**never** accepting arbitrary free-text drills and **never** creating `academy_competency_verifications` rows (`ADR-013`).
    - **Rollout Runbook:** Production rollout follows `docs/operations/ACADEMY_V2_ROLLOUT_AND_CUTOVER_RUNBOOK.md` (1. idempotent baseline seed → 2. freeze active cohort snapshots → 3. `shadow_log` until zero `legacy_only_eligible` regressions → 4. explicit owner sign-off to set `ACADEMY_V2_GRADUATION_MODE=v2_enforced`, with instant zero-migration rollback to `legacy`).
- **Canonical Docs & Code:**
  - `docs/design/ACADEMY_COMPETENCY_ARCHITECTURE_V2.md`
  - `docs/operations/ACADEMY_V2_ROLLOUT_AND_CUTOVER_RUNBOOK.md`
  - `swimbuddz-backend/docs/design/ACADEMY_COMPETENCY_ARCHITECTURE_V2.md`
  - `swimbuddz-backend/docs/operations/ACADEMY_V2_ROLLOUT_AND_CUTOVER_RUNBOOK.md`
  - `docs/design/ACADEMY_INDEPENDENT_CURRICULUM_AND_DRILLS_DESIGN.md` *(Superseded V1 reference — pedagogical taxonomy & seed catalogue)*
  - `docs/academy/MODULAR_CURRICULUM_PATHWAY.md`
  - `swimbuddz-backend/services/academy_service/models/curriculum_library.py`
  - `swimbuddz-backend/services/academy_service/models/requirements.py`
  - `swimbuddz-backend/services/academy_service/models/competency.py`
  - `swimbuddz-backend/services/academy_service/routers/curriculum_library.py`
  - `swimbuddz-backend/services/academy_service/routers/requirements.py`
  - `swimbuddz-backend/services/academy_service/routers/competencies.py`
  - `swimbuddz-backend/services/academy_service/routers/drill_assignments.py`
  - `swimbuddz-backend/services/academy_service/routers/reports.py`
  - `swimbuddz-backend/services/academy_service/tasks/reporting.py`
  - `swimbuddz-backend/services/academy_service/services/requirements_resolver.py`
  - `swimbuddz-backend/services/academy_service/services/parity.py`
  - `swimbuddz-backend/scripts/seed/academy_curriculum_v2.py`
  - `swimbuddz-frontend/src/app/(admin)/admin/academy/curriculum-library/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/academy/requirements/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/academy/competencies/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/club-applications/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/strokelab/[jobId]/_components/StrokeLabResultSections.tsx`
  - `swimbuddz-frontend/src/app/coach/students/[enrollmentId]/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/academy/enrollments/[id]/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/academy/passport/page.tsx`

---

## ADR-011: Calendar Activity Projection, Event-Backed Sessions & Consolidated "My Swims" IA
- **Status:** Settled & Enforced (Oct 2026, PRs `#279`, `#281`, `#282`, `#101`, `#104`, `#106`, `#108`, `#110`, `#169`, `#172`)
- **Context & Why:**
  - Splitting calendar discovery, booked sessions, and attendance history across separate sidebar routes confused members, and hiding published upcoming sessions behind a mandatory "Recommended" filter made members think no swims were scheduled. Meanwhile, Community Swims needed both Event discovery and Session operations (capacity, payment, ride-share, volunteers, attendance).
- **Decision & Non-Negotiable Invariants:**
  - **Calendar Projection (`CALENDAR_ACTIVITY_PROJECTION.md`):** `gateway_service` projects activities from `sessions_service` and `events_service` keeping `source`, `activity_type`, `primary_audience`, `audiences`, `visibility`, and `tier_access` separate.
  - **Event-Backed Sessions (`community_swim`):** `events_service` owns shared title, description, start/end, venue, capacity, and visibility (synchronizing edits to linked Sessions); `sessions_service` owns pricing, guest policy, booking, payment, attendance, volunteers, and ride-share. Event RSVP fails closed whenever a Session is linked.
  - **My Swims Single Workspace (`/account/swims`):** Provides four clear tabs (**Upcoming**, **Booked**, **History**, **All**) with published upcoming sessions visible by default and **Recommended for you** as an opt-in filter.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/architecture/CALENDAR_ACTIVITY_PROJECTION.md`
  - `swimbuddz-frontend/UI_FLOWS.md`

---

## ADR-012: Session Media Vault, Immutable S3 Originals, Attendee Collections & Member Clip Editor
- **Status:** Settled & Enforced (Oct 2026, PRs `#336`, `#339`, `#340`, `#342`, `#347`, `#362`, `#96`, `#134`)
- **Context & Why:**
  - Buffering large iPhone MOV/HEIC files through FastAPI exhausted server memory/disk, and exposing raw uncurated session footage publicly violated member consent.
- **Decision & Non-Negotiable Invariants:**
  - **Direct-to-S3 Multipart Originals (`MEDIA_VAULT.md`):** Uploads go directly to the private S3 bucket via signed multipart URLs (capped at 2 GiB/video and 20 GiB/vault for member self-uploads) and are verified via `HeadObject`. Original files are immutable and never overwritten.
  - **Automatic Review Proxies & Hover Previews:** `media-worker` generates browser-ready H.264/AAC review proxies and muted hover quick-previews under `vault-derivatives/`. Publication to the public gallery copies only approved + consent-cleared items.
  - **Attendee Media Collections & Clip Editor:** Verified session attendees (including default-Present Academy learners) can view their session's media collection and create personal video clips with isolated per-recording timeline/job state.
  - **Student Self-Upload Visibility in Session Vaults:**
    - In session vaults (`MediaVault.session_id` populated, `owner_member_id` is null), uploaded items are indexed with `MediaItem.uploaded_by == actor.auth_id`.
    - Both personal upload lists (`list_my_swim_uploads` at `/vaults/my-swim-uploads`) and session video collections (`my_session_videos` at `/vaults/sessions/{id}/my-videos`) explicitly include `MediaItem.uploaded_by == actor.auth_id` in their query filters. Student contributors can always view the footage they submitted even when default session visibility is set to `selected_members` prior to manual tagging.
  - **Universal Clip Editor Mounting, Curator Editorial Parity & Standing Curator Role (updated 1 Dec 2026):**
    - The video trimmer (`MemberClipTool.tsx`) is mounted directly within `VaultVideoDialog.tsx` (synced to the video playhead with Start/End capture and preview playback) so admins, curators, and permitted members can review and cut clips from any vault dialog without navigating away.
    - Both **admins (`actor.is_admin`)** and **vault curators (`effective_vault_role in ("curator", "admin")`)** are exempt from the `item.allow_member_clips` gate, session-attendance checks, and the 5-clip daily member limit. `MediaVaultClip.requested_by_role` carries that authorization into `media-worker` so admin/curator clip builds never fail on `allow_member_clips=false`.
    - Curators and admins can **save a trimmed clip back into the vault** (`save_to_vault=true`), creating a new H.264/AAC `MediaItem` linked via `source_media_id` (`review_status="shortlisted"`, `"Clip"` tag, immediate thumbnail + playback) without modifying the immutable original. `media-worker` flushes the new `MediaItem` before linking `MediaVaultClip.saved_media_item_id` (enforcing FK order), scales `ffmpeg` timeouts for long clips, and stores user-safe error messages. `cleanup_expired_member_clips` strictly skips `save_to_vault=true` clips so saved vault items are never erased.
    - **Arbitrary-Duration Millisecond Clip Editor, Custom Tagging & Background Preview Loading (3 Dec 2026):** Curators and admins are exempt from the 90-second member clip cap and can cut arbitrary durations (e.g. from 40+ minute recordings) using sub-second granular sliders (`0.01s` step + frame/sub-second nudge controls), direct `MM:SS.ms` / `HH:MM:SS.ms` timestamp inputs, and exact sub-second playhead capture, with a single unambiguous save/download action, toast feedback, and multi-clip progress tracker. Both the video lightbox and clip cutter support typing to search existing tags or create new custom tags on the fly. Preview transcoding runs asynchronously in `media-worker` so fresh videos continue preparing even if the curator closes the player or leaves the page, surfaced via live per-card badges (`Preparing preview…` / `Prepare & watch` / `Watch`) and a 1-click **Prepare all previews** batch action.
    - **Curator Editorial Parity:** Curators bypass the 72-hour contributor upload window so they can upload edited videos back into past vaults; can tag featured swimmers / associate sessions (`PATCH /{vault_id}/items/assignment`), manage item visibility (`PATCH /{vault_id}/items/visibility`, keeping the approved + consent-cleared gate), share cleared items with individual members (`POST /{vault_id}/items/shares`), search swimmers via a curator-scoped endpoint (`GET /{vault_id}/member-search`), manage additive/removable labels and `review_notes`, view/download ZIP & Social 4:5 exports on `/account/media-vault/[id]`, and triage photos/videos in-player with Prev/Next navigation. Destructive S3 deletion, vault settings/retention, and access grant administration remain **admin-only**.
    - **Standing Curator Grants (`media_vault_standing_grants`):** Admins can assign a member a standing `curator`/`contributor`/`viewer` role (ongoing or dated, revocable in one click) that dynamically covers all active non-deleted, non-archived **operational** SwimBuddz vaults (`owner_member_id IS NULL`) — including newly created future vaults — while strictly **excluding** member-owned personal self-upload vaults (`owner_member_id IS NOT NULL`). Standing grants are cleaned up on admin hard delete (`ADR-015`).
    - **Curator Navigation & Rich Vault Metadata:** Users with vault assignments see a conditional **Media Curator** sidebar link (and compact Dashboard card), first-class **Assigned Vaults** and **Curator Library** tabs on `/account/media-vault` (synced via `useSearchParams()`), and Volunteer Hub access even before general volunteer onboarding. Vault responses expose explicit `is_assigned` (true only for admins, active `MediaVaultGrant`, or active `MediaVaultStandingGrant`) so **Assigned Vaults** excludes regular attendee session access and personal `My Swim Uploads` vaults; single-vault views (`SessionMediaWorkspace` and `/account/media-vault/[id]`) lock `VaultLibrary` to that vault ID, let attendees see their own pending uploads, and explain when unreviewed/uncleared session footage is still pending curation. Vault list responses include `session_type`, `programme_label` (`Academy`/`Club`/`Community`/`Event`/`Standalone`), `location_area` (e.g., `Yaba`, `Victoria Island`, `Ago`), `video_count`, `photo_count`, `shortlisted_count`, and `social_ready_count`, with default empty-vault filtering so curators focus immediately on vaults containing footage.
  - **Mobile Background Upload UX & Queue Minimization:**
    - When uploading large multi-file batches on mobile devices, users can minimize the upload panel into a floating bottom progress pill displaying overall progress percentage, byte count, and completion tally.
    - Screen wake-lock is automatically requested and re-acquired on browser `visibilitychange` (tab reactivation) so long-running uploads proceed reliably without screen sleep interruptions.
  - **Bandwidth Ledger (`media_transfer_logs`):** Reconciles presigned download authorizations against S3 server access logs.
  - **Bounded reconciliation and database traffic (16 Nov 2026):** Preserve immutable S3 delivery evidence and bytes, classify preview/derivative requests as unattributed, and retry originals only in bounded due batches with exponential backoff and terminal expired/exhausted states. Effective S3 bandwidth includes derivative delivery separately from matched originals and pending original estimates; it is not Supabase egress. Member safety checks fetch only account activity, swimming background and emergency-contact completeness, without changing clearance rules or the Attendance worker cadence. Reporting reads suppress unrelated ORM relationships while retaining the hourly refresh and domain-owned definitions. Hidden admin tabs suspend queue polling and refresh on return. Connection reuse remains an opt-in media-worker-only pilot capped at two connections with no overflow; evaluate query/auth-event deltas and actual daily egress/log ingestion before wider adoption. The 100 MB/day egress and 20 MB/day log targets are validation targets, not established results.
  - **Measured follow-up and polling failures (17 Nov 2026):** Connection churn must be attributed by container before expanding the scoped pool pilot. Preserve row locks and membership/financial semantics while loading only membership for membership mutations, then joining the complete response once after commit. Announcement audience filters accept only the existing community/club/academy enum values: prospect or unknown membership labels must not cause repeated unread-count failures or grant additional access. Keep the existing public-community and programme announcement visibility rules unchanged. Passive observation stores only aggregate header/byte counts; diagnostics must not retain credentials, packet payloads or member data.
  - **Approved Members/Chat canary scope (17 Nov 2026):** The owner explicitly superseded the media-worker-only configuration limit after a passive six-minute sample attributed about 86% of received pooler TCP payload to Members, Chat and Communications, and a bounded read-only probe showed connection reuse reduced receive traffic for identical reads. Prepare independent default-off Members API and Chat API switches, each hard-capped at one retained connection per process with zero overflow; tag their application names and retain disabled prepared statements/pre-ping. This authorizes the reviewable canary PR, not enabling or deploying it automatically. Existing media-worker settings and every other service stay unchanged. Measure equivalent windows and provider egress before any wider rollout.
  - **Members-only production activation (19 Nov 2026):** The owner explicitly approved activating the prepared Members API canary, persisting its production deployment flag and recreating only that API. Keep the existing application image, one retained connection per process and zero overflow; leave Chat, media and every other service unchanged. Record a rollback point and compare actual connections, response errors/latency and scheduled workloads. Initial socket/request checks do not prove a full-day egress reduction; require a complete provider-usage day before evaluating the next role. No schema, financial-record or billing-plan change is authorized by this activation.
  - **Chat-only production activation (22 Nov 2026):** After the Members canary remained healthy across complete provider-usage days, the owner explicitly approved enabling the existing Chat API reuse switch, persisting its production deployment flag and recreating only Chat with its current application image. Keep one retained connection per process with zero overflow; Members stays unchanged and media reuse stays off. Preserve chat authorization, role reconciliation and moderation configuration. Save rollback metadata, compare matched traffic/request windows and check errors before retaining the test. Daily pooler egress remained above the remaining free-tier budget before this step; short socket/traffic checks cannot establish sustainable provider-billed savings. No schema, financial-record or billing-plan changes are part of this activation.
  - **Background worker & reporting egress controls (23 Nov 2026):** After Members and Chat pooling alone still left Shared Pooler egress at 245–254 MB/day against ~124 MB/day remaining budget, 24-hour container logs, 3.5-day container network totals, passive TCP captures, and `pg_stat_statements` attributed ~75–85% of pooler traffic to two October background changes (the Oct 18 hourly 44-member cross-service quarterly reporting rebuild and the Oct 20 every-5-minute unbounded Academy attendance history rescan) plus unpooled idle polling workers. With owner approval, this supersedes the 16 Nov cadence freeze while preserving all ADR-004, ADR-012, and ADR-019 invariants:
    - *Reporting:* Refresh current-quarter member and community reports twice daily (`02:10` and `19:10 UTC`, `run_at_startup=False`) instead of hourly; cache cohort sessions across students within a batch; skip the duplicate `/internal/wallet/member-summary` call when `/internal/wallet/reporting-summary` already supplies wallet totals; and skip/scope `Club` and `Pod` table queries on per-member `/internal/members/reporting-summary` requests.
    - *Attendance:* Split `reconcile_academy_defaults` into a bounded 48-hour lookback every 15 minutes (`task_reconcile_recent_academy_defaults`, fetching cohort sessions first and skipping cohorts with no eligible started included class before student/clearance/DB lookups) plus a full active-cohort historical safety repair once daily (`02:15 UTC`) and at startup. Schedule ADR-019 `task_sync_swim_rewards` every 10 minutes + startup instead of every 1 minute.
    - *Idle & reconciliation workers:* Deduplicate `reconcile_pending_membership_payment_state` via `payment_metadata["pending_tier_projection_set_at"]` so unchanged pending payments do not `PATCH` Members every run; skip volunteer grant refreshes on closed/review media vaults and run `task_sync_session_vaults` every 4 hours (`task_reconcile_vault_bandwidth` and `task_backfill_vault_video_previews` hourly); relax empty-queue/fallback sweeps (`operational_email_outbox` 5m, pending notifications/payments/session retries/event reminders 10–30m); and run cross-service chat/projection reconciliation safety nets every 6 hours + startup instead of hourly. No schema migration, financial-record mutation, or wider DB pool rollout is included.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/design/MEDIA_VAULT.md`
  - `swimbuddz-backend/docs/operations/MEDIA_VAULT_BANDWIDTH_RECONCILIATION.md`

---

## ADR-013: Stroke Lab AI Video Analyzer & Total Immersion (TI) Coaching Doctrine
- **Status:** Settled & Enforced (Jul–Nov 2026, PRs `#208`, `#210`, `#232`, `#439`, v2 reliability upgrade)
- **Context & Why:**
  - Generic LLM swim advice often tells adult learners to "kick harder" or "pull harder" (increasing drag and exhaustion) or hallucinates underwater catch/crossover faults that are impossible to see from an above-water side camera.
  - Furthermore, default 1 FPS static video processing misses ~0.8–1.0s arm recoveries, Gemini 2.5/3.x thinking tokens truncate JSON when `max_tokens` is tight, newer late-2026 model IDs (e.g. `gemini-3.8-flash`, `gemini-3.5-flash-lite`) can silently return `$0.00` from LiteLLM pricing tables (blinding cost circuit breakers), and `ultralytics` `yolov8-pose` carries AGPL commercial licensing obligations.
- **Decision & Non-Negotiable Invariants:**
  - **TI-Informed Priority Order (`STROKELAB_TI_COACHING_KNOWLEDGE_BANK.md`):** Stroke Lab coaches efficiency-first in strict order: **1. Balance & Comfort → 2. Drag Reduction & Streamline (Shape the Vessel) → 3. Whole-Body Rotation & Propulsion**, prescribing **one focal point / drill at a time**.
  - **Strict Camera-Angle Visibility Rules ("Honesty Over Helpfulness"):** Never diagnose underwater catch/pull from above-water clips, and never claim midline crossover from side-on footage. Return `unclear` / `unavailable` when an aspect is not visible.
  - **Controlled Staged Pipeline Over Autonomous Agent Swarms (25 Nov 2026):** Keep fixed, deterministic ARQ-orchestrated stages (`Gate → Segment/Pose → Chunk/Aspect Coach → Verify → Grade → Aggregator → Compare`) with bounded per-attempt call/spend circuit breakers rather than free-roaming multi-agent debates.
  - **Explicit Video FPS, Hybrid Key Stills & Thinking-Token Headroom:** Pass explicit `video_metadata.fps` (default `4.0` FPS on ~4s stroke chunks, configurable via `STROKELAB_COACH_VIDEO_FPS`) and optional high-resolution key frames alongside chunk video (`STROKELAB_COACH_CHUNK_HYBRID_STILLS`) for Gemini 3+ video calls; enforce `reasoning_effort="low"` and `max_tokens >= 4096` headroom for thinking-model JSON responses, plus resilient JSON object extraction.
  - **Fail-Safe Cost Accounting for New Models:** Maintain a conservative fallback token-rate table (anchored on standard post-promo Jan 2027 rates, e.g., `gemini-3.8-flash` `$1.50/$7.50` per 1M tokens) in `providers/base.py` so per-attempt and daily AI cost circuit breakers never report `$0.00` on models absent from LiteLLM's bundled pricing JSON.
  - **Graded 3-Tier Gate, Runtime Verification & Safe TI Drill Grounding:** The gate emits graded `profile_quality` (`clean | partial | poor`) plus explicit `catastrophic_flags` while preserving 3-tier `clean / borderline / refuse` UX. Deterministic post-VLM verification (`pipeline/verify.py`) enforces closed-enum verdicts, runtime ADR-013 honesty/visibility bans (including overhead body-line sink suppression and side-on crossover rejection), cross-stroke consensus across sampled chunks, and optional selective second-model adjudication (`STROKELAB_COACH_ADJUDICATOR_MODEL`) only for uncertain top findings. Drills map deterministically to the curated beginner-safe TI drill catalog (`analysis/drills.py`, aligned with `ADR-010`) rather than unvetted free-text LLM advice.
  - **Permissive Pose Engine & Zero-Cost Longitudinal Progress:** Support an Apache-2.0 `rtmlib` / `onnxruntime` (`RTMPose`) pose recovery backend (`STROKELAB_POSE_ENGINE`) alongside `yolov8` to remove AGPL exposure, and attach deterministic zero-VLM-cost longitudinal progression diffs (`pipeline/compare.py`) comparing verified aspect verdicts against a swimmer's previous completed freestyle analysis.
  - **Coach-Labeled Multi-Config Bake-Off Before Model Swaps:** Benchmark candidate models and input modes (starting with 25–30 stratified coach-labeled clips, scaling to 100+) across repeated runs via `validation/bakeoff_eval.py`, tracking coach inter-rater agreement, repeatability, refusal accuracy, honesty violations, and Jan-2027 unit cost before changing production defaults.
  - **Public & Member Analyzer:** Public guest analyzer enforces compute isolation, verified email ownership, credit checks, cost circuit breakers, and worker ready-emails (`STROKELAB_PUBLIC_ANALYZER_DESIGN.md`).
- **Canonical Docs & Code:**
  - `docs/design/STROKELAB_TI_COACHING_KNOWLEDGE_BANK.md`
  - `docs/design/STROKELAB_VLM_COACH_DESIGN.md`
  - `docs/design/STROKELAB_PUBLIC_ANALYZER_DESIGN.md`
  - `swimbuddz-backend/docs/design/STROKELAB_MVP_ENGINE_EVALUATION_20261121.md`
  - `swimbuddz-backend/services/ai_service/pipeline/verify.py`
  - `swimbuddz-backend/services/ai_service/pipeline/compare.py`
  - `swimbuddz-backend/services/ai_service/validation/bakeoff_eval.py`

---

## ADR-014: Public Pool Directory, Pool-Specific Assessments & Weather Integration
- **Status:** Settled & Enforced (Aug–Oct 2026, PRs `#202`, `#348`)
- **Context & Why:**
  - Swimmers in Lagos need a trustworthy directory of pools with verified depth, hygiene, and safety ratings, while distinguishing community-contributed pool submissions/corrections from official SwimBuddz inspections.
- **Decision & Non-Negotiable Invariants:**
  - `pools_service` manages the Public Pool Directory (`/pools`), separating community pool submissions vs. existing-pool correction moderation from official **SwimBuddz Pool Assessments**, requiring approved public cover photos, and integrating pool weather forecasts.
- **Canonical Docs & Code:**
  - `docs/design/WEATHER_SERVICE_DESIGN.md`
  - `swimbuddz-backend/services/pools_service/`

---

## ADR-015: Member Identity Audit (`MemberNameChange`), Self-Service Guardrails & Soft/Hard Delete
- **Status:** Settled & Enforced (Oct–Nov 2026, PRs `#389`, `#392`)
- **Context & Why:**
  - Self-service name edits must be auditable to prevent identity swapping on paid enrollments, and Admin member deletion must support both reversible account deactivation (Soft Delete) and full GDPR/test-account purge (Hard Delete) without silent failures or orphaned auth records.
- **Decision & Non-Negotiable Invariants:**
  - **Self-Service Name Changes:** Recorded immutably in `member_name_changes` (`MemberNameChange`) with actor and before/after values.
  - **Soft Delete (`mode = "soft"`):** Sets `Member.is_active = False`, hides the member from active tabs on `/admin/members`, displays them under the **Deactivated** tab with a `Deactivated` badge, and allows one-click **Reactivate Account**.
  - **Hard Delete (`mode = "hard"`):** Purges member records across all services (`payments`, `attendance`, `academy`, `communications`, `events`, `transport`, `media`, `members`) respecting FK constraints (`RESTRICT`/`NO ACTION` child rows cleaned up first; Pod Leads blocked with `409 Conflict` until reassigned), commits the database transaction first, and **only then** deletes the Supabase Auth user. Before cross-service destructive operations the gateway must preflight Pod Lead references and reject deletion of payments referenced by shared Academy bank receipts allocated to other learners. Stop at the first service failure; this is still not a distributed transaction, so operators must review partial failures before retrying. Any downstream failure is surfaced to the admin UI—never masked with a false success toast.
  - **Append-Only Competency Ledger Retention on Hard Delete (Nov 2026):** `academy_competency_verifications` and `academy_competency_revocations` (`ADR-010`) store untied source UUIDs (no FK to `enrollments` or `student_progress`) and enforce `BEFORE UPDATE OR DELETE` immutability triggers (`guard_academy_competency_ledger`). Standard admin hard delete removes operational enrollments and `StudentProgress` cleanly without FK failure while intentionally retaining append-only competency audit records (whose read projection automatically degrades to `recheck_required` once source `StudentProgress` is purged). Formal statutory/GDPR erasure of immutable ledger rows requires an explicit out-of-band compliance procedure and must never silently bypass the runtime immutability trigger.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/services/gateway_service/app/routers/cleanup.py`
  - `swimbuddz-backend/services/members_service/routers/members/admin.py`
  - `swimbuddz-frontend/src/app/(admin)/admin/members/page.tsx`

---

## ADR-016: Git Branching Flow (`feature/* → develop → main`), Migration Discipline & Clean Worktrees
- **Status:** Settled & Enforced (Ongoing, PRs `#321`, `#363`)
- **Context & Why:**
  - Committing directly to `main` or `develop`, hand-editing Alembic migrations, or leaving dozens of merged git worktrees with `.next` build caches caused branch drift, multi-head Alembic failures in production, and disk exhaustion.
- **Decision & Non-Negotiable Invariants:**
  - **Branching Flow & Release Boundary (updated 26 Nov 2026):** All changes MUST be developed on a feature/fix branch (`feature/*`, `fix/*`, `codex/*`), merged via PR **only into `develop`** across all SwimBuddz repositories (`swimbuddz-docs`, `swimbuddz-backend`, `swimbuddz-frontend`, `swimbuddz-analyzer`), and promoted via PR from `develop` to `main`. **AI agents must never push or merge directly to `main`/production** — the owner manually reviews and promotes `develop → main` for production releases. Keep `main` and `develop` synced between local and `origin`.
  - **Migrations:** Always generate migrations via `./scripts/db/migrate.sh <service>_service "description"`, register new models in `alembic/env.py` (`SERVICE_TABLES`), and ensure a single Alembic head per service.
  - **Verified recovery before production migrations (16 Nov 2026):** Deployment must first capture a private logical backup of application `public` and Supabase `auth` schemas, restore that archive into an isolated PostgreSQL instance, and compare all table counts from the same exported source snapshot. A failed dump, restore or comparison stops deployment before migrations or service replacement. Retain checksums, migration versions, the prior running-image manifest and private runtime configuration outside the checkout. Keep multiple recovery points; never publish dumps or secrets as CI artifacts. This is a migration recovery backup, not a complete Supabase project/S3 disaster-recovery copy. Restore is an explicit maintenance operation after pausing writers and reconciling post-backup transactions; never automatically restore a live database on deployment failure.
  - **Production Docker disk recovery (20 Nov 2026):** A release can fill the host while unpacking images because Docker keeps the running stack and tagged rollback layers. Check free blocks and inodes on Docker's storage filesystem, clear unused build cache, and review retention before retrying through the normal release job. Keep at least five verified recovery points and incident pins. Retire older local image tags only after operator review. The verified database backup gate remains required.
  - **Separated DB Backup vs. Local Docker Image Retention & Shared Base Layer (23 Nov 2026 — supersedes the 20 Nov 2026 local-image retention rule):** Verified database dumps + release manifests (~6 MB/release) and unpacked local Docker rollback images (~10.8 GB/release before layer sharing) have vastly different storage costs and must be managed separately on the 96 GB production host.
    - **Database backups & manifests:** Keep at least 5+ verified logical backups (`database.dump`, `verified.json`, `.env.prod`, `compose-shell.env`, `release.json`) on disk; automated image pruning must **never** delete database backups, verification records, or release directories.
    - **Local Docker rollback image sets (`prune_rollback_images.py`):** Retain all **currently running container images**, **active single-service canary/incident pins** (`operational-backups/canaries/*/image-pin.json` and any release directory containing a `.keep-images` marker), **required infrastructure images** (`postgres:17-alpine`, `redis:7-alpine`, `traefik:v3`), the **in-flight deployment's newly captured recovery point**, and the **latest 2 distinct verified rollback image sets** (`ROLLBACK_IMAGE_RETENTION_COUNT=2`, configurable). Automatically retire older `swimbuddz-rollback:*` tags, superseded unverified/failed attempt tags, and orphaned non-running `ugodaniels/swimbuddz-*:latest` leftovers (recording a `retired-images.json` receipt in each retired verified point directory) before pulling and after successful deployment.
    - **Pre-pull disk headroom gate:** After pre-pull pruning and before `compose pull`, require at least `MIN_DEPLOY_FREE_GIB` (default `15` GiB) free on Docker's storage mount and fail fast with diagnostics rather than filling the root disk mid-pull.
    - **Shared Python dependency base layer (`Dockerfile.python-base`):** Build one content-addressed multi-arch base image (`swimbuddz-python-base:<deps_hash>` from `Dockerfile.python-base`, `pyproject.toml`, and `constraints.txt`) once per dependency change and base all 18 deployed service images on it, while keeping a local multi-stage fallback (`ARG BASE_IMAGE=deps-base`) so local `docker compose build` works standalone. Sharing the ~540 MB Python dependency layer across all services and releases reduces per-release disk growth from ~10.8 GB to ~0.1–1 GB.
  - **Worktree & Cache Hygiene:** Prune merged worktrees and temporary `.next` / Postgres test clusters immediately after merging so local disk space stays clean.

---

## ADR-017: Swimwear Size Chart Acknowledgment & Store Purchase Experience
- **Status:** Settled & Enforced (Nov 2026)
- **Context & Why:**
  - Members purchasing swimwear (such as *Full Coverage 2-Piece Swim Set*) were getting blocked at checkout with `400 "Size chart acknowledgment required for swimwear products"` because the size chart acknowledgment was only checked locally on the product page and was never sent in `CheckoutStartRequest` or surfaced on the `/store/checkout` page.
  - Additionally, purchasing single gear items required cumbersome multi-step navigation (Add to Cart → find cart link → Cart page → Checkout), while multi-item purchasers lacked clear feedback on cart contents and post-add next steps.
- **Decision & Non-Negotiable Invariants:**
  - **Cart Enrichment & Size Chart Invariants:** Backend `CartResponse` and `CartItemResponse` must explicitly report `requires_size_chart_ack` and `size_chart_url`. When any item in the cart requires size chart acknowledgment, the `/store/checkout` page renders a prominent amber acknowledgment checkbox above the payment action, and passes `size_chart_acknowledged: true` in `CheckoutStartRequest`. If not acknowledged, checkout is cleanly prevented client-side before calling the API.
  - **Single-Item "Buy Now" & Multi-Item Actions:** **Buy Now** starts a one-SKU checkout for the selected variant and quantity without adding to, converting, or clearing the member's saved cart; the active cart, its coupon, and other saved items remain available for a later purchase. **Add to Cart → Cart → Checkout** accumulates multiple SKUs and purchases them together in one order/payment attempt. The server accepts a validated variant UUID and quantity (1–50) using backwards-compatible `/store/checkout/start?buy_now_variant_id=...&buy_now_quantity=...`, snapshots current server-owned price and actual Store tier discount, checks stock and swimwear size acknowledgment, and converts only an isolated Buy Now cart. Saved cart coupons do not automatically apply to an unrelated Buy Now checkout. The frontend must distinguish these actions and preserve Buy Now selections through login redirects.
  - **Store Navigation & Return Paths:** In `StoreHeader`, the top-left return arrow (`ArrowLeft`) is strictly context-aware: when inside the store (`/store/product/*`, `/store/cart`, `/store/checkout`), it links back to `/store` ("← Store") so shoppers browsing multiple items never get dumped on the main website homepage (`/`). The main site link ("← Home") is only shown on the root store catalog (`/store`). Furthermore, the product detail page provides an explicit "Back to Store" link; successful Add to Cart shows a temporary confirmation with a "View Cart" action rather than a permanent multi-action banner. The header cart remains available, while header login preserves the current store path in `?redirect=`.
  - **Post-Auth Store Checkout & Deep-Link Return Invariant:** Explicit safe return paths passed via `/login?redirect=...` or `/confirm?next=...` — especially standalone public/storefront routes (`isStandaloneReturnPath`: `/store/*`, `/pool-access/*`, `/experiences/*`, `/guest-pass/*`, `/tips/*`) — must return the user directly to their destination after authentication and pending-registration completion. Pending Academy upgrade requests (`requested_tiers: ["academy"]` with inactive/expired Academy), unfinished swim-profile onboarding, admin login routing (`/admin/dashboard`), and active coach routing (`/coach/dashboard`) only apply default fallbacks when no explicit safe destination is present (or for non-standalone member routes requiring onboarding), and must never hijack a shopper clicking **Login to Checkout** (`/store/checkout`).
- **Canonical Docs & Code:**
  - `swimbuddz-backend/services/store_service/routers/orders.py`
  - `swimbuddz-backend/services/store_service/routers/cart.py`
  - `swimbuddz-backend/services/store_service/schemas/main/cart.py`
  - `swimbuddz-frontend/src/app/(public)/store/checkout/page.tsx`
  - `swimbuddz-frontend/src/app/(public)/store/product/[slug]/page.tsx`
  - `swimbuddz-frontend/src/app/(public)/store/cart/page.tsx`
  - `swimbuddz-frontend/src/app/(auth)/login/page.tsx`
  - `swimbuddz-frontend/src/lib/registration.ts`
  - `swimbuddz-frontend/src/lib/returnPath.ts`

---

## ADR-019: One Bubble per confirmed swim day

- **Status:** Settled & Enforced (19 November 2026; automatic reward-trigger revision approved 22 November 2026). Earn one spendable Bubble per eligible Club, Academy, or organised community swim day, up to three different days in each Lagos Monday–Sunday week. This replaces earlier four/eight-session and streak offers. Existing rewards from other sources remain separate.
- **Automatic attendance and rewards (supersedes manual verification):** Confirmed bookings and regular included Academy classes default to Present; coaches/admins record exceptions. After the session ends, Attendance reconciles qualifying Present/Late records into Wallet automatically. There is **no extra confirm-swimmers action**. Do not treat pending bookings, guest participation without qualifying recorded attendance, or a student's self-report as independent proof of a reward. No automatic financial backfill for sessions before 22 November 2026; manually verified historical awards remain preserved.
- Count every qualifying physical session toward achievements, including repeat same-day swims and swims over the weekly cap. Wallet credits promotional Bubbles at ₦100 each. If a member is subsequently marked Absent/Excused/Cancelled or the session is cancelled, immediately reverse **unspent swim promotional Bubbles** with an auditable compensating transaction. Never take purchased Bubbles, spend through an active checkout hold, or make wallet balances negative. Already spent rewards create an offset against future swim rewards. All recalculations and deliveries must be idempotent and replay-safe.
- The member dashboard shows this week’s progress and links to the full My Swims view. My Swims shows confirmed activity, swim-specific Bubbles, wallet value, streaks and achievements. Both surfaces use the same Wallet summary. This makes a repeat visit understandable even for prepaid learners whose classes do not involve a checkout.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/services/attendance_service/services/swim_rewards.py`
  - `swimbuddz-backend/services/wallet_service/services/swim_rewards.py`
  - `swimbuddz-backend/services/attendance_service/alembic/versions/73b8ec042d91_auto_queue_swim_attendance.py`
  - `swimbuddz-frontend/src/components/swims/SwimRewards.tsx`
  - `swimbuddz-frontend/src/lib/my-swims.ts`

---

## ADR-020: Member Dashboard Redesign, Simplified Navigation & Unified Rewards Hub
- **Status:** Settled & Enforced (23 November 2026)
- **Context & Why:**
  - Feature accretion stacked 10+ full-width banners on `/account`, duplicated the member's greeting across the top bar and `GreetingHero`, buried Quick Actions below passive analytics, and exposed five overlapping top-level swim links (`Book My Next Swim`, `Find a Swim`, `My Swims`, `SwimBuddz Calendar`, `Explore Pools`).
  - Meanwhile, the full `SwimRewards` panel on `/account/bookings` pushed actual upcoming swims off-screen, derived swim counts and `"First swim"` badges solely from post–22 Nov `wallet_verified_swims` rows (contradicting existing members' recorded `Year to Date` attendance), left `/account/wallet/rewards` disconnected with a 10-row sum bug and a stale `requires_admin_confirmation = true` flag on `verified_swim_day`, and formatted swim reward reversals with raw session UUIDs outside Reward History.
- **Decision & Non-Negotiable Invariants:**
  - **All-Time Swimming Milestones vs. Post-22 Nov Swim Bubbles:** Swimming milestone counts (`all_time_swims`, `all_time_active_weeks`, `all_time_best_streak`, `all_time_current_streak`) and swim badges (`First swim`, `10 swims`, `50 swims`, `100 swims`) count **all-time attended swimmer sessions** (`PRESENT`/`LATE` on started/completed non-cancelled sessions from `attendance_service`), matching Dashboard attendance totals. Financial **Swim Bubbles** (`week_days`, `weekly_limit`, `bubbles_earned`, `bubbles_credited`, `reward_value_naira`) remain strictly scoped to the `ADR-019` programme starting **22 November 2026** (no financial backfill). The lock-holding `reconcile_swim` settlement path must never perform cross-service HTTP calls; all-time milestone enrichment runs strictly on the read-only `GET /api/v1/wallet/rewards/swims` path with graceful fallback.
  - **Rewards Placement Across Surfaces:**
    - **Dashboard (`/account`):** Compact weekly reward progress (`0 of 3 days`) is unified with live wallet balance inside one **Wallet & Rewards** hero card, paired with an inline `+1 🫧` cue on the Next Swim card when eligible.
    - **My Swims (`/account/bookings`):** Renders a slim, collapsible 1-row swim rewards strip so **Upcoming / Calendar / History** remain immediately visible above the fold.
    - **Wallet → Rewards (`/account/wallet/rewards`):** Serves as the single full rewards hub displaying All-Time Swimming Milestones, Weekly Swim Bubbles Programme, accurate server-computed lifetime `total_bubbles_awarded` (across full history, net of swim reversals), automatic rule metadata (`verified_swim_day.requires_admin_confirmation = false`), and plain-English Reward History including swim reward reversals (never exposing raw session UUIDs).
  - **Simplified Sidebar & Action-First Dashboard IA:**
    - Fold `Book My Next Swim` out of the top-level sidebar into the Dashboard and My Swims primary booking CTA (preserving `/account/book-next-swim` for deep links). Keep top-level swim links focused on **Dashboard**, **My Swims**, **Find a Swim**, and **Explore Pools**, keep **SwimBuddz Calendar** accessible without competing as a 5th top-level swim link, and surface **Rewards** directly under **Wallet & Payments**.
    - Replace duplicate top-bar + `GreetingHero` greetings with a single clean header showing independent programme pills (`ADR-001`) and live Wallet balance.
    - Use an action-first 2-column desktop bento layout (Next Swim + Wallet & Rewards hero → Quick Actions → Updates & Community + compact 2026 Swim Summary without the ambiguous YTD `"Bubbles"` tile and linking `Sessions` to `/account/bookings?view=history`).
- **Canonical Docs & Code:**
  - `swimbuddz-backend/services/attendance_service/routers/internal.py`
  - `swimbuddz-backend/services/attendance_service/services/swim_rewards.py`
  - `swimbuddz-backend/services/wallet_service/services/swim_rewards.py`
  - `swimbuddz-backend/services/wallet_service/routers/rewards_member.py`
  - `swimbuddz-frontend/src/components/layout/MemberLayout.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/bookings/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/wallet/rewards/page.tsx`
  - `swimbuddz-frontend/src/components/swims/SwimRewards.tsx`

---

## ADR-021: Independent Account Registration, Modular User Journeys & Store-First Access
- **Status:** Settled & Enforced (24 November 2026)
- **Context & Why:**
  - Requiring every new registrant to pick a swimming programme (`Community` / `Club` / `Academy`), enter full contact/address details, and declare a swimming level at `/register` created unnecessary friction for Store-only shoppers, Pool Access visitors, and browsers who simply want an account first.
  - Conversely, hiding contact fields while leaving them in `isStepValid()` or bouncing already-authenticated users from `/explore` → `/club` / `/community` / `/academy` back into `/register` broke signup and trapped logged-in users in registration loops. Similarly, overly broad post-auth heuristics risked sending returning unpaid programme applicants (`approved_unpaid` / `payment_pending`) back to `/explore` or hijacking active Academy students away from `/account/academy`.
- **Decision & Non-Negotiable Invariants:**
  - **Identity-Only General Account Registration (`/register`):**
    - Regular (non-coach, non-upgrade) account creation is decoupled from swimming programme selection and requires only core identity credentials (`firstName`, `lastName`, `email`, `password >= 8 chars`) plus terms confirmation. Phone, location, and swimming level are collected later at programme onboarding or Store delivery checkout.
    - Coach signup (`?coach=true`) still collects and validates contact details (`phone`, `country`, `state`, `city`).
    - *"How did you hear about SwimBuddz?"* (`acquisition_source`) stays available on regular signup as an **optional** non-blocking field so flywheel attribution is preserved without slowing down checkout signups.
    - Omitted optional fields must be sent as `undefined` (never `""` or a default `"Nigeria"` country) when calling `POST /api/v1/pending-registrations/`.
  - **Authenticated Pass-Through on `/register` & Store Header Preservation:**
    - When an already-authenticated user visits `/register` (excluding `?upgrade=true` and `?coach=true`), the page immediately forwards them to `safeReturnPath(next) ?? destinationForGoal(goal)` (or `getPostAuthRedirectPath()` / `/admin/dashboard` for admins) so marketing CTAs reached from `/explore` (`/club` → `/register?goal=club`, `/community` → `/register?goal=community`, `/academy` → `/register?goal=academy`) never trap signed-in users on the signup form.
    - `StoreHeader` preserves the current store path on both **Login** (`/login?redirect=...`) and **Join** (`/register?next=...`).
  - **Modular Post-Auth Routing (`src/lib/journeys.ts` + `src/lib/registration.ts`):**
    - Explicit standalone storefront/offering destinations resume immediately (`ADR-017`); stale programme requests never hijack explicit session or profile deep links.
    - Active Academy learners (`academyActive`) keep precedence over secondary `club: requested` status so they still land on `/account/academy` on plain login.
    - Accounts with pending/unpaid programme obligations (`payment_pending`, `approved_unpaid`, `expired` on Academy/Club, or `payment_pending`/`expired` on Community) are never classified as `isFreshRegistration` and route directly to `/account/billing?required=<tier>` rather than `/explore`.
    - Truly fresh identity-only accounts with no destination, no requested programme, and no pending obligation land on `/explore` (which surfaces Academy, Club, Community, Store, Pools, `/account`, and `/account/orders`).
    - An explicit Community signup still continues to checkout after email confirmation. A confirmed Community payment with its entitlement applied takes the member to `/account` by default with a welcome/activation confirmation, so the next step is immediately visible when their swim setup is incomplete. A saved access destination takes precedence. Pending bank transfers and incomplete activation stay on the payment confirmation/billing surface (with a clear link to finish swim setup while transfer verification is pending).
    - **Unified Setup Visibility (`getMemberSetupStatus`) & Timezone Default (updated 1 Dec 2026):** Dashboard (`/account`), Sidebar (`MemberLayout`), and Onboarding share one canonical setup-status evaluator breaking swim setup into real steps (`Core profile & photo`, `Emergency contact & pools`, `Swimming background`, plus Club/Academy readiness when applicable) for accurate step progress (`0% → 33% → 67% → 100%`), a sidebar remaining-steps badge, and a slim non-blocking top setup nudge bar on non-onboarding member pages (including mobile). When `profile.time_zone` is unset during onboarding, the form auto-prefills the browser's detected timezone (falling back to `Africa/Lagos`), while `TimezoneCombobox` surfaces UTC offset, live local time, global country/abbreviation aliases (Nigeria/WAT, UK/GMT, Ghana, USA/EST/PST, Canada, UAE, South Africa, Kenya, etc.), and one-tap clear/change.
  - **Store-Only Order Access (`middlewareAccess.ts`):**
    - `/account/orders` is included in `paywallAllowedPrefixes` so registered Store customers can track orders without purchasing an annual swimming membership, while swimming programme routes (`/club/*`, `/academy/*`, `/sessions/*`) remain gated by server-backed tier entitlements (`ADR-001`).
- **Canonical Docs & Code:**
  - `swimbuddz-frontend/src/app/(auth)/register/page.tsx`
  - `swimbuddz-frontend/src/app/(auth)/register/__tests__/RegisterPage.test.tsx`
  - `swimbuddz-frontend/src/components/registration/RegistrationEssentialsStep.tsx`
  - `swimbuddz-frontend/src/app/(public)/explore/page.tsx`
  - `swimbuddz-frontend/src/lib/journeys.ts`
  - `swimbuddz-frontend/src/lib/registration.ts`
  - `swimbuddz-frontend/src/lib/middlewareAccess.ts`
  - `swimbuddz-frontend/src/components/store/StoreHeader.tsx`
  - `swimbuddz-frontend/UI_FLOWS.md`
  - `swimbuddz-frontend/ROUTES_AND_PAGES.md`

---

## ADR-022: Payments & Credits Streamlined Layout, All-Swim YTD Summary & Dashboard Polish
- **Status:** Settled & Enforced (25 November 2026)
- **Context & Why:**
  - Review of the member portal surfaced five UX and data accuracy gaps:
    1. On `/account/wallet/rewards`, the Weekly Swim Bubbles card repeated the same earning rule three times in a row (and a fourth time in the rules list directly below).
    2. On `/account`, the Next Swim card repeated `My Swims` and `Other swims` secondary links even though Quick Actions and the sidebar already surface both directly underneath/beside it.
    3. The Dashboard's **2026 Swim Summary** (`fetchYTDStats`) fired four separate quarterly report requests (`Q1–Q4`) per page load, counted only one `primary_segment` per quarter while `pool_hours` counted all swims, truncated streaks across quarter boundaries (`Math.max`), silently dropped quarters without snapshots, and failed (`403`) for members without active annual community membership.
    4. The Dashboard's `Latest updates` block occupied prime real estate even when empty (`No new announcements at the moment.`) or pinned indefinitely.
    5. On `/account/billing` (**Payments & Credits**), paid-up members had to scroll past three empty `"Nothing here right now."` obligation cards, a high-urgency black `₦0` box, a dead `#bank-transfer-receipts` anchor when no transfer was pending, duplicate `/api/v1/members/me` fetches, and four collapsed `<details>` toggles — two of which could expand into empty blank boxes (`OutstandingSessionFeesCard` returning `null`, and `ProductPaymentReceipts` filtering out all paid payments lacking `checkout_quote` metadata).
- **Decision & Non-Negotiable Invariants:**
  - **Single-Pass Rewards Copy (`SwimRewards.tsx`):** Show dynamic weekly status text only when it conveys live state (1+ earned days, today counted, weekly cap reached, or reversal offset). Keep one concise 1-line rule footnote and a single-sentence launch note when `bubbles_earned === 0 && all_time_swims > 0`.
  - **Focused Next Swim Hero (`NextSwimDashboardFocus.tsx`):** Present one primary CTA button + inline `+1 🫧` reward cue (plus the attention link only when bookings need action), omitting redundant `My Swims` / `Other swims` links.
  - **All-Swim YTD Attendance Summary (`GET /api/v1/attendance/me/ytd-summary`):** Provide one lightweight Attendance endpoint computing YTD `sessions_attended` (all `PRESENT`/`LATE` swimmer sessions across Club, Academy, and Community in Lagos time), `sessions_recorded` (`PRESENT + LATE + ABSENT`, excluding `EXCUSED`/`CANCELLED` per `ADR-004`), `attendance_rate`, `pool_hours`, and true cross-quarter Lagos-week `streak_longest` / `streak_current` for any authenticated member. The Dashboard uses this single endpoint rather than fanning out 4 quarterly report requests.
  - **Conditional Dismissible Updates Strip (`/account`):** Never render an empty announcements box on the Dashboard. Surface a slim dismissible banner only when an active published announcement is pinned or published within the last 14 days (remembering dismissal per announcement ID in `localStorage`).
  - **Streamlined Payments & Credits (`/account/billing`, extending `ADR-008`):**
    - Preserve all `ADR-008` trust invariants (server-aggregated obligations, incomplete-source warning banner, Bubbles kept separate from Store credit, double-payment protection for pending transfers).
    - Reuse `useMemberProfile()` instead of firing a duplicate `/api/v1/members/me` request.
    - Pair **Payment Status** (calm emerald `All caught up` at `₦0`; amber/rose urgency only when `> ₦0`) beside **Your Credits** in a 2-column top overview, and hide empty obligation groups (`Needs payment`, `Coming up`, `We're checking your payment`) when `serverOverview` loaded cleanly.
    - Render `PendingTransfersCard` with human-readable purpose labels only when pending transfers exist, and never render a dead `#bank-transfer-receipts` anchor when none exist.
    - Replace the four collapsed `<details>` sections with clean visible tabs (**Memberships & Plans** showing Annual Membership, Club, Academy, and Membership History; **Payment History** showing *all* payments with expandable quote breakdowns whenever `checkout_quote` metadata is present). Render `OutstandingSessionFeesCard` only when unpaid session bookings actually exist.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/services/attendance_service/routers/member/lists.py`
  - `swimbuddz-backend/services/attendance_service/schemas/main.py`
  - `swimbuddz-frontend/src/components/swims/SwimRewards.tsx`
  - `swimbuddz-frontend/src/components/dashboard/NextSwimDashboardFocus.tsx`
  - `swimbuddz-frontend/src/components/dashboard/YTDStatsOverview.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/billing/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/billing/_billing/FinancialOverviewCard.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/billing/_billing/ProductPaymentReceipts.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/billing/_billing/PendingTransfersCard.tsx`

---

## ADR-023: Detachable Multi-Tenant Ledger Core, Zero-Coupling Finance Intelligence & End-to-End Treasury / Store Procurement Loops
- **Status:** Settled & Enforced (25 November 2026)
- **Context & Why:**
  - The owner confirmed that `ledger_service` must be engineered from the ground up as a **detachable, multi-tenant accounting engine** capable of onboarding other companies later (SwimBuddz Ltd is Tenant #1) while remaining focused on SwimBuddz's live operations today.
  - The 20 Nov emergency crash fix (`#434`) removed cross-service Python imports from `ledger_service` but left raw SQL queries against 12 SwimBuddz domain tables (`payments`, `enrollments`, `academy_class_plans`, `club_enrollments`, `store_orders`, etc.) inside `services/ledger_service/routers/intelligence.py`. That coupled `ledger_service` to SwimBuddz schemas, broke detachability, and contained two reporting bugs (`enrollment_installments` counted dropped learners' unpaid installments; `active_enrollments` omitted `dropout_pending`).
  - Meanwhile, `ledger_service` still resolved only a single default org, hardcoded `NGN` / `stanbic` / `moniepoint` / SwimBuddz account codes in Treasury/Reports/Recognition, broke multi-bank `cash_position` and `cash_projection` whenever an org had != 2 banks, and left four Store Procurement ↔ Treasury accounting loops half-wired (goods receipts/COGS not posting to Ledger, supplier invoices unable to link verified bank settlements, returns not reversing inventory valuation/COGS, approved credit orders unable to fulfill or collect partial repayments, and no receipt file uploads).
- **Decision & Non-Negotiable Invariants:**
  - **Zero-Coupling Detachable `ledger_service`:**
    - `ledger_service` MUST NEVER import another service's Python package AND MUST NEVER execute raw SQL against non-ledger database tables. Both invariants are enforced by automated unit tests (`test_service_runtime_boundaries.py`).
    - Multi-tenant request resolution supports explicit `X-Ledger-Org-Id` header with strict active `LedgerUser` membership verification in that org, falling back to `LEDGER_DEFAULT_ORG_ID` (or sole-org DB fallback only when `count(orgs) == 1`) so SwimBuddz single-tenant callers work seamlessly.
    - Dedicated `LEDGER_DATABASE_URL` support allows `ledger_service` (and its Alembic migrations) to run on a dedicated `NOBYPASSRLS` Postgres role or standalone database without repointing other services. All ledger and `treasury_*` tables enforce RLS `org_id` policies (`test_ledger_rls_and_org.py`).
    - Organization provisioning (`POST /internal/ledger/organizations`) and user org listing (`GET /admin/finance/organizations`, `GET/PATCH /admin/finance/organizations/current`) support vertical-agnostic CoA templates (`generic_smb.yaml` alongside `sports_club.yaml`), org-driven `base_currency`, metadata-driven bank account classification (`cash_position`), metadata-driven deferred-revenue recognition (`recognition.py`), metadata-driven protected system accounts, and N-bank `cash_projection` (1, 2, or 3+ attested banks).
  - **Gateway-Aggregated SwimBuddz Finance Intelligence (Superseding 20 Nov `ledger_service` Raw SQL):**
    - `GET /api/v1/admin/finance/intelligence` is served by **`gateway_service`** (`services/gateway_service/app/routers/finance_intelligence.py`), NOT `ledger_service`.
    - Gateway authenticates the caller strictly against `ledger_service` (`GET /admin/finance/users/me`, forwarding bearer token + `X-Ledger-Org-Id`, failing closed on 401/403/503; global admin never substitutes for Ledger membership), then fans out over authenticated service-role HTTP to service-owned internal summary endpoints: `payments_service` (`/internal/payments/finance-summary`), `academy_service` (`/internal/academy/finance-summary`), `members_service` (`/internal/members/club-finance-summary`), and `store_service` (`/internal/store/finance-summary`).
    - `academy_service` joins `enrollment_installments` to `enrollments` restricted to active/recoverable statuses (`enrolled`, `dropout_pending`) so `dropped` learners never inflate pending/missed installment totals, and reports `dropout_pending_enrollments` explicitly alongside `active_enrollments`.
  - **Treasury Disbursement & Liability Settlement Loop:**
    - `TreasuryRequest.kind` supports `expense`, `funding`, and **`liability_settlement`** (e.g., paying `2110 Accounts Payable` supplier invoices or `Refunds Payable` from a verified bank debit, posting `DR <Liability Account> / CR <Bank Account>`). `GET /admin/finance/treasury/liability-ledger-options` lists postable org liability accounts.
    - Every request still requires separation of duties (requester cannot approve, confirm, or post their own request), bank-statement debit evidence before confirmation, and owner attestation before ledger posting.
  - **End-to-End Store Procurement ↔ Ledger Loops (Owner Policy Confirmed 25 Nov 2026):**
    - **Goods Receipt & Opening Valuation Posting:** Verified goods receipts (`POST /procurement/orders/{id}/receive`) post idempotent `DR store_inventory / CR accounts_payable` journals to `ledger_service`; independently approved opening stock valuations (`POST /procurement/openings/{id}/decision`) post `DR store_inventory / CR retained_earnings`. Failed Ledger calls record `ledger_sync_status = "pending_retry"` with explicit replay endpoints (`sync-ledger`)—never silently swallowed.
    - **Fulfilled Order COGS (Legacy Unvalued SKU Policy):** Fulfilling (`PICKED_UP`/`DELIVERED`) a paid or credit-approved order posts idempotent `DR cogs_store / CR store_inventory` using deterministic moving weighted-average cost (`consumption_cost_minor`) for all **valued** SKUs. **Unvalued legacy SKUs** remain fulfillable operationally without fabricating ₦0 COGS; they record explicit `StoreCostEvent(event_kind="sale_unvalued")` rows surfaced in Finance Intelligence (`unvalued_fulfilled_orders_count`) until opening valuations are approved.
    - **Supplier Invoice Settlement:** Independently approved supplier invoice settlements (`POST /procurement/invoices/{id}/settlements`, Finance Owner only, requester/creator separation enforced) record partial or full payments in `store_supplier_invoice_settlements`, prevent overpayment, verify linked Ledger journal entries via authenticated Ledger HTTP check when provided, and update `verified_paid_minor`.
    - **Fulfilled Order Returns & Cost Reversal:** `POST /procurement/orders/{order_id}/returns` looks up the original `sale` cost events, enforces non-over-return bounds, restores `InventoryItem.quantity_on_hand` + `StoreInventoryValuation` + `StoreCostEvent(event_kind="return_restock")` and posts reversing `DR store_inventory / CR cogs_store` for `restockable` returns, or records `return_damaged` shrinkage audit events without inflating sellable stock for `damaged` returns.
    - **Approved Store Credit Fulfillment & AR Collection (Owner Policy Confirmed):** Independent Finance Owner approval of a `StoreTradeReceivable` (never self-approved by requester or buyer, including founder) posts `DR accounts_receivable / CR revenue_store` immediately and unlocks controlled order fulfillment (`PROCESSING` → `PICKED_UP` / `DELIVERED`) while keeping `OrderStatus.PAID` strictly gated on settlement. Verified partial/full repayments (`POST /procurement/receivables/{id}/payments`, Finance Owner only, buyer separation enforced) post `DR <bank> / CR accounts_receivable`, increment `verified_paid_minor`, and mark the receivable `settled` + stamp `order.paid_at` (and `PAID` if not yet fulfilled) once 100% settled.
  - **Private Finance & Procurement Receipt Uploads (`finance_document`):**
    - `media_service` supports `purpose="finance_document"` in private S3 storage (PDF/images, up to 15 MB), accessible strictly to the uploader, platform admins/service-role, and active `ledger_service` Finance members (verified via forwarded bearer token to `/admin/finance/users/me`, failing closed on outage).
    - Treasury requests, bank snapshots, Store goods receipts, opening valuations, supplier invoices/settlements, and credit repayments accept optional opaque `evidence_media_id` UUIDs alongside text `evidence_reference` so `ledger_service` retains zero coupling to `media_service`.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/docs/design/ACCOUNTING_SERVICE_BOUNDARIES_AND_REUSE.md`
  - `swimbuddz-backend/docs/design/FINANCE_INTELLIGENCE_PROCUREMENT.md`
  - `swimbuddz-backend/docs/operations/FINANCE_AND_PROCUREMENT_USER_GUIDE.md`
  - `swimbuddz-backend/services/ledger_service/app/db.py`
  - `swimbuddz-backend/services/ledger_service/app/deps.py`
  - `swimbuddz-backend/services/ledger_service/routers/organizations.py`
  - `swimbuddz-backend/services/ledger_service/routers/treasury.py`
  - `swimbuddz-backend/services/ledger_service/coa_templates/generic_smb.yaml`
  - `swimbuddz-backend/services/gateway_service/app/routers/finance_intelligence.py`
  - `swimbuddz-backend/services/store_service/routers/procurement.py`
  - `swimbuddz-backend/services/store_service/routers/admin_inventory/_helpers.py`
  - `swimbuddz-backend/services/media_service/routers/media.py`
  - `swimbuddz-backend/tests/unit/test_service_runtime_boundaries.py`
  - `swimbuddz-frontend/src/app/(admin)/admin/finance/treasury/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/finance/intelligence/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/store/procurement/page.tsx`

---

## ADR-024: Store Post-Purchase Order Lifecycle, Returns/Exchanges & Shared Refund Infrastructure
- **Status:** Settled & Enforced (25 November 2026; supersedes the legacy Store "All sales are final / store credit only" policy)
- **Context & Why:**
  - The Store previously lacked any customer-initiated cancellation, modification, return, exchange, or cash refund workflow. Worse, `OrderStatus` conflated payment, fulfillment, cancellation, and refund into a single enum; `Order.total_ngn` stored the post-credit/post-Bubbles cash remainder (breaking refund validation on Bubbles/Store-Credit orders); `StoreCreditTransaction` rows were never written and store credit was silently lost on cancellation; cancelling a paid order in Admin created no refund obligation; and `emit_settlement_to_ledger` folded all `gross - net` Paystack settlement differences into `expense_psp_fees`, which would double-count Paystack API refunds.
  - Meanwhile, Nigeria's FCCPA grants statutory remedies for defective, damaged, or misdescribed goods regardless of voluntary store policies, and SwimBuddz sells a mix of `stocked`, `preorder`, `dropship`, and `consignment` items across Paystack, manual bank transfers, Bubbles, and Store Credit.
- **Decision & Non-Negotiable Invariants:**
  - **Four Separated Concepts (Order, Fulfillment, Payment, Case/Refund):**
    - `store_orders` tracks `payment_status` (`unpaid`, `pending_review`, `paid`, `partially_refunded`, `refunded`, `failed`) and `fulfillment_status` (`not_started`, `awaiting_preparation`, `processing`, `ready_for_pickup`, `picked_up`, `shipped`, `delivered`, `cancelled`, `returned`) independently while keeping legacy `status` synchronized for backward compatibility.
    - `order_total_ngn` preserves the true net order value (`subtotal - discount + delivery_fee`), while `cash_payable_ngn` / `total_ngn` preserves the cash remainder after `store_credit_applied_ngn` and `bubbles_applied`.
    - `StoreOrderCase` (`store_order_cases` + `store_order_case_items`) tracks every customer post-purchase case (`cancel_request`, `variant_swap`, `return_exchange`, `defect_claim`) with reason codes, photo evidence, inspection outcome, policy overrides (`override_reason` required), and linked refund status.
  - **Fulfillment-State & Sourcing-Aware Cancellation/Swap Policy:**
    - **Unpaid orders (`pending_payment` / `payment_failed`):** Customers may self-cancel after a live payment check under lock with `payments_service`. If a Paystack charge already succeeded, cancellation fails closed; if a manual bank-transfer receipt is staged (`pending_review`), self-cancel is blocked and routed to admin review (`ADR-003`).
    - **Paid, `awaiting_preparation` (`stocked` items only):** Customers may **self-cancel immediately** (releasing reserved stock, restoring `StoreCredit` via idempotent `StoreCreditTransaction` records, refunding captured Bubbles, and auto-creating + initiating a Paystack refund or queueing a verified bank-transfer refund in `payments_service`).
    - **Paid `preorder`, `dropship`, or `consignment` items — and any order in `processing` or `ready_for_pickup`:** Cancellation is **request-only** (`cancel_request`) so admins can check supplier PO commitment and pool-bag packing before approving.
    - **Same-price variant swap (`variant_swap`):** Allowed while unpaid or `awaiting_preparation` for active, in-stock variants of the same product at the exact same unit price, performing an atomic inventory reservation swap with zero payment mutation. Priced edits/upgrades continue to follow the audited difference-payment pattern (`ADR-008`).
    - **`shipped` orders:** Cancellation is disabled; orders move to post-delivery return/exchange.
  - **Post-Handover Returns, Exchanges & FCCPA Statutory Floor:**
    - **Change-of-mind / wrong size after pickup or delivery (non-defective):** Allowed within **7 calendar days** of `delivered_at` / `fulfilled_at` for unused, unopened items (swimwear strictly requires unworn condition with hygiene seals and tags intact). Approved remedies are **size/color exchange**, **Store Credit**, or **Bubbles** (never defaulting to cash refund); the original delivery fee is non-refundable and customers drop off at a pool session (free) or cover return dispatch.
    - **Defective, damaged, misdescribed, or wrong item supplied (`defect_claim`):** Always eligible regardless of voluntary return restrictions or swimwear hygiene rules (FCCPA statutory compliance), entitling the customer to **full refund to the original payment method (including delivery fee)** or **free replacement**.
    - **Return Inventory Inspection & COGS Conservation:** Receiving a physical return requires an explicit inspection condition (`restockable`, `damaged`, `hygiene_unsellable`). Only `restockable` items increment `InventoryItem.quantity_on_hand` (`InventoryMovementType.RETURN`) and reverse their proportional weighted-average cost into `StoreInventoryValuation` + `StoreCostEvent`; damaged or hygiene-unsellable returns are never added back to sellable stock.
  - **Shared Refund Infrastructure (`payments_service.refunds`), Paystack API & Ledger Invariants:**
    - `payments_service` owns a first-class `refunds` table shared across Store, Academy, Club, and Sessions (while domain policies remain owned by each service).
    - Every cash refund runs under `SELECT ... FOR UPDATE` on `Payment` enforcing `SUM(active_refunds.cash_refund_kobo) <= paid_kobo`, unique `idempotency_key`, and multi-tender pro-rata preservation (promotional discounts are never cashed out; cash returns to cash, Bubbles to Bubbles, Store Credit to Store Credit).
    - **Paystack API refunds enabled from Release 1:** Paid Paystack transactions refund via `POST /refund` with webhook reconciliation (`refund.pending`, `refund.processing`, `refund.processed`, `refund.failed`, `refund.needs-attention`) plus manual status sync. Transactions older than Paystack's 1-year refund window fall back to verified manual bank transfer.
    - **Verified manual bank-transfer refunds:** Support free NUBAN verification via `PaystackClient.resolve_account` and require an `external_bank_reference` before transitioning to `completed`.
    - **Two-step Double-Entry Ledger & Settlement Deduction Split:** Approving a cash refund posts `DR revenue_store` (or original purpose account) / `CR refunds_payable` (`2130`); completing disbursement posts `DR refunds_payable` / `CR paystack_clearing` (Paystack refund) or `CR bank_operating_ngn` (bank transfer). `emit_settlement_to_ledger` drains `paystack_clearing` by `net + fees_minor` (booking only actual PSP fees to `expense_psp_fees`) so Paystack refund deductions netted against settlements are never double-counted as PSP fees.
    - **No silent paid-order cancellation:** Admin raw status updates cannot transition a paid order directly to `cancelled`; admins must use the audited **Cancel & Issue Refund** workflow or approve a `StoreOrderCase`.
  - **Industry-Standard Stocked / Preorder / Dropship Inventory & Handover Rules (27 Nov 2026 — Option A Strict):**
    - **Stocked:** Reserves stock at checkout (`quantity_reserved += qty`), preventing overselling while keeping physical `quantity_on_hand` unchanged until handover. On handover (`picked_up` or `delivered`), deducts both `quantity_on_hand` and `quantity_reserved` and posts moving-average COGS (or `sale_unvalued` if unvalued).
    - **Preorder (FIFO auto-allocation + strict receipt gate):** Allows checkout at `0` stock (`is_preorder = True`, `sourcing_type = "preorder"`). Whenever stock arrives for that variant (PO Goods Receipt, Admin Inventory Restock, restockable return, payment confirmation while stock is on hand, or another order's cancelled reservation), `allocate_stock_to_paid_preorders` (`preorder_allocation.py`) **automatically reserves arriving units FIFO for the oldest paid unfulfilled preorder orders first**, so only leftover stock becomes available to new buyers. On handover, preorder lines consume their explicit/FIFO reservation plus any needed unreserved `quantity_on_hand` (never disturbing other buyers' reservations), and **strictly block with `409 Conflict` if insufficient stock has been received** — ensuring no preorder is fulfilled off-books without stock/COGS tracking.
    - **Dropship:** Supplier ships directly to the customer without entering SwimBuddz warehouse inventory. Never claims warehouse reservations and on handover skips `InventoryItem` deduction while **always emitting an explicit `StoreCostEvent(sale_unvalued)`** (`evidence="dropship-fulfilled-order:{order_id}"`) so Finance tracks missing supplier cost until matched to a supplier invoice/payout.
    - **Per-Variant Backorder ("Continue selling when out of stock") & 3-State Storefront Variant UX (27 Nov 2026):** `ProductVariant.allow_backorder` (default `False`, Alembic `h20261127bko`) enables per-variant backordering on `stocked` products (configurable per variant or in bulk from Admin → Store → Products → Edit). When a customer orders a `stocked` variant whose `quantity_available < requested_qty` and `allow_backorder=True`, checkout locks any immediately available units with an order-scoped `RESERVATION` movement (`reference_type="order", reference_id=order.id`) and marks the line `is_preorder=True` / `sourcing_type="preorder"` so the unreserved remainder is automatically allocated FIFO when stock arrives and governed by Option A strict handover + request-only cancellation rules. On `/store/product/[slug]`, option swatches and chips visually distinguish **In stock** (crisp full opacity), **Pre-order** (amber border/dot/`Pre` tag, CTA adapts to `Pre-order Now`), and **Out of stock** (clickable for photo preview, dimmed with diagonal slash on swatches or dashed `line-through` on text chips, with purchase buttons disabled and a compact availability legend when mixed states exist).
    - **Fulfillment-type-aware admin transitions & transparent errors:** `/admin/store/orders` displays the actual backend error detail on rejected status updates (never hardcoding a payment-verification message) and filters status dropdown transitions by `fulfillment_type` (`pickup` → `ready_for_pickup` → `picked_up`; `delivery` → `shipped` → `delivered`, while permitting recovery to `picked_up` or `delivered` for any pickup order already in `shipped`).
- **Canonical Docs & Code:**
  - `docs/store/STORE_OPERATIONS.md`
  - `docs/store/STORE_ARCHITECTURE.md`
  - `swimbuddz-backend/services/payments_service/models/refund.py`
  - `swimbuddz-backend/services/payments_service/routers/refunds.py`
  - `swimbuddz-backend/services/payments_service/services/paystack_client.py`
  - `swimbuddz-backend/services/payments_service/services/ledger_emit.py`
  - `swimbuddz-backend/services/store_service/models/cases.py`
  - `swimbuddz-backend/services/store_service/services/order_policy.py`
  - `swimbuddz-backend/services/store_service/routers/order_actions.py`
  - `swimbuddz-backend/services/store_service/routers/admin_cases.py`
  - `swimbuddz-frontend/src/app/(member)/account/orders/[id]/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/store/orders/[id]/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/store/cases/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/payments/page.tsx`

---

## ADR-025: Mobile-First Swim Cards, Evergreen Weekly Swim Bubbles Card & Low-Latency Session Checkout
- **Status:** Settled & Enforced (26 November 2026)
- **Context & Why:**
  - On narrow mobile viewports (~375px), Upcoming Swims cards on `/account/bookings` and session cards on `/account/find-a-swim` placed a shrinking `flex-1` title/time block on the same flex line as a wide status pill (`"Scheduled for your Club"`) and action button, squeezing the session title and time to the left edge and visually colliding with the status pill.
  - On `/account/wallet/rewards`, the Weekly Swim Bubbles card still displayed launch-date boilerplate (`"SWIM BUBBLES PROGRAMME · SINCE 22 NOV 2026"`, `"Automatic · ₦100 / 🫧"`, and a second `"launched 22 Nov 2026"` paragraph) that repeated information already visible in the metric tiles and **Ways to Earn Bubbles** directly below.
  - Loading `/sessions/[id]/book` (the session booking & payment page) suffered severe latency from five stacked bottlenecks: (1) a 4-step frontend serial waterfall (`getCurrentAccessToken` → `getSession` → `ride-configs` → `members/me + wallet/me`) all blocking `setLoading(false)`, (2) a double-fired `loadExistingBooking` effect (`[params.id, session]`) downloading the member's entire lifetime `sessions/bookings/me` and `attendance/me` (with `include_session=true`, triggering another 100-session batch lookup), (3) `GET /sessions/{id}` performing up to 5 serial internal HTTP hops including a hidden `media_service` profile-photo lookup inside `members/by-auth/{auth_id}` that `sessions_service` discarded, (4) `GET /transport/sessions/{id}/ride-configs` making an HTTP call to `sessions_service` even when a session had zero ride configs and executing 40–70 N+1 SQL queries when ride configs existed, and (5) `BundleBookingFlow` loading ride configs serially after sessions.
- **Decision & Non-Negotiable Invariants:**
  - **Mobile-First Swim Cards (`/account/bookings`, `/account/find-a-swim`):**
    - Status badges render as `inline-flex shrink-0 whitespace-nowrap` pills so they never wrap ambiguously or collide with time/location lines.
    - On mobile (`< sm`), swim cards stack cleanly in full-width zones: status pill above → full-width title + time/pool location + unbooked notice → separated footer action bar (`Book this swim` / `Details` or `Details` / `+ Add`). On `sm:` and above, cards transition to a clean 2-column horizontal row (`flex-col sm:flex-row sm:items-center sm:justify-between`) without squeezing text.
  - **Evergreen Weekly Swim Bubbles Copy (`SwimRewards.tsx`):**
    - Remove the `"SWIM BUBBLES PROGRAMME · SINCE 22 NOV 2026"` eyebrow, the `"Automatic · ₦100 / 🫧"` header badge, and the `"Swim Bubbles launched 22 Nov 2026…"` disclaimer paragraph (and drop `"(since 22 Nov 2026)"` from the My Swims strip mini-tile).
    - Keep **one single muted rule line** at the bottom of the Weekly Swim Bubbles card: `"1 🫧 (₦100) per eligible swim day, up to 3 days/week · Reversed if absent or cancelled."`
  - **Low-Latency Session Booking & Payment Pipeline:**
    - **Single-hop internal member access (`GET /internal/members/by-auth/{auth_id}/membership`) & opt-in photos (`include_photo=false`):** `sessions_service` resolves member ID + normalized membership in 1 `members_service` HTTP call with 0 `media_service` calls; booking/attendance member-ID resolution passes `include_photo=false` to `/internal/members/by-auth/{auth_id}`.
    - **Concurrent single-session access checks:** `evaluate_session_access_for_member` dispatches cohort, pod, club, and event checks concurrently via `asyncio.gather`.
    - **Single-session booking/attendance filters:** `GET /sessions/bookings/me`, `GET /sessions/bookings/me/unpaid`, and `GET /attendance/me` accept optional `session_id` so checkout performs 0-or-1-row indexed lookups (and `/attendance/me` is queried with `include_session=false`).
    - **Zero-N+1, short-circuiting `GET /transport/sessions/{session_id}/ride-configs`:** Query `SessionRideConfig` first (returning `[]` immediately with 0 cross-service HTTP calls when none exist), and batch `RideArea`, `PickupLocation`, grouped `RideBooking` counts, and `RouteInfo` into constant SQL queries.
    - **Non-blocking parallel checkout mount (`sessions/[id]/book` & `BundleBookingFlow`):** Fire `getSession`, `/members/me`, `ride-configs`, `/wallet/me`, and single-session `bookings/me?session_id=...` concurrently in one mount effect (never re-firing on `[session]` state changes), and render the booking form as soon as `session` + `member` resolve while ride-share and wallet balance hydrate seamlessly.
- **Canonical Docs & Code:**
  - `swimbuddz-backend/services/members_service/routers/internal/lookups.py`
  - `swimbuddz-backend/services/members_service/routers/internal/membership.py`
  - `swimbuddz-backend/libs/common/service_client/members.py`
  - `swimbuddz-backend/services/sessions_service/routers/member.py`
  - `swimbuddz-backend/services/sessions_service/routers/bookings.py`
  - `swimbuddz-backend/services/sessions_service/services/session_access.py`
  - `swimbuddz-backend/services/attendance_service/routers/member/lists.py`
  - `swimbuddz-backend/services/transport_service/routers/routes.py`
  - `swimbuddz-frontend/src/app/(member)/account/bookings/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/find-a-swim/page.tsx`
  - `swimbuddz-frontend/src/components/swims/SwimRewards.tsx`
  - `swimbuddz-frontend/src/app/(sessions)/sessions/[id]/book/page.tsx`
  - `swimbuddz-frontend/src/app/(sessions)/sessions/bundle/[bundleId]/book/BundleBookingFlow.tsx`

---

## ADR-026: Member Swim Scorecard — Progressive Multi-Stroke Progression, 3-Tier Trust Model & Audience-Scoped Visibility (27 November 2026)
- **Status:** Settled & Enforced (Nov 2026)
- **Context & Why:**
  - Member swimming signals were scattered across Quarterly Reports (attendance/streaks), Academy milestones, Club Readiness assessments, Stroke Lab video analyses, and Volunteer tiers, with no unified way to track what strokes and sub-skills a swimmer can perform, how far they can swim continuously, or efficiency metrics like Strokes Per Length (SPL), Stroke Rate (SPM), SWOLF, and time/pace benchmarks.
  - Limiting scorecards to Club members only would lose the before-and-after progression story from Community → Academy → Club (`ADR-001`, `ADR-010`), whereas collapsing beginners into a single 0–100 grade or showing intimidating empty metrics would violate adult-learning principles (`ADULT_LEARNING_PRINCIPLES.md`) and TI's *Efficiency over Speed* doctrine (`ADR-013`).
- **Decision & Non-Negotiable Invariants:**
  - **Universal Living Swim Scorecard with Progressive Depth:** Owned by `members_service` and keyed to `member_id`. Every active member gets Layer 1 (**Water Foundations & Safety**), Layer 2 (**6-Domain Multi-Stroke & Sub-Skills Matrix**: Foundations, Freestyle, Backstroke, Breaststroke, Butterfly, Turns/Starts/Open Water), headline `max_distance` logging, Stroke Lab AI summary, and Layer 4 (**Consistency & Community Strip**). Active **Club members** (verified via `has_current_club_access` per `ADR-001`, never raw `primary_tier`), **Coaches**, and **Admins** unlock full Layer 3 **Performance & Efficiency Benchmarks** (`time_trial`, `spl`, `stroke_rate`, `swolf`, `open_water`), longitudinal trend charts, and **Coach/Pod-Lead Verified Benchmark Days**.
  - **No Single Punitive Grade:** Never collapse a swimmer into one composite score or letter grade. Skills use four encouraging stages (`not_started`, `learning`, `confident`, `mastered`).
  - **Strict Boundary with Quarterly Reports:** Swim Scorecard (`/account/scorecard`) is the living all-time capability & progression identity; Quarterly Reports (`/account/reports`) remain time-boxed periodic activity recaps.
  - **3-Tier Trust & Verification Model (`self_logged` | `strokelab_ai` | `coach_verified`):**
    - `self_logged` updates never overwrite or downgrade a `coach_verified` baseline (`verified_proficiency` is preserved losslessly), and **never** unlock `is_safety_gate=true` competencies, Club Readiness (`ADR-005`), or Academy graduation (`ADR-010`). Members cannot delete `coach_verified` benchmarks.
    - `strokelab_ai` metrics (`stroke_rate_spm`, `body_roll_proxy_degrees`, `breath_balance_left_ratio`, TI focus) are read live from `ai_service` over HTTP without exposing private video URLs to non-owners.
    - `coach_verified` competencies are auto-projected from passed `ClubReadinessAssessment` rows and Academy milestone summaries, or explicitly verified/recorded (individually or in batch Benchmark Days) by **Admins**, **Coaches**, or **Pod Leads** (strictly scoped to active members of Pods the caller actively leads with active Club access).
  - **Pool-Length Awareness & Server-Computed Efficiency:** Lap efficiency metrics (`spl`, `swolf`) strictly require `pool_length_m` (optionally linked to `pools_service.pools.id`) so different Lagos pool lengths (12.5m, 15m, 20m, 25m, 50m) are never conflated. `pace_per_100m_seconds` and single-length `swolf_score` are server-computed whenever inputs allow.
  - **Audience-Scoped Visibility & Privacy Enforcement:** Enforced server-side via `project_scorecard_for_viewer`. Raw Stroke Lab findings, `verifier_notes`, `member_notes`, in-progress/unverified skills, and attendance/punctuality percentages are **always private** (self, coaches, admins; Pod Leads see operational skill/benchmark notes only for active members of Pods they lead). Pod-mates (`pod_visibility_enabled`, default `true`) see verified positive highlights only (verified strokes unlocked, Club Ready badge, positive recognition, plus verified distance/pace only if `show_benchmarks_to_pod=true`). Public shareable cards (`/scorecard/[token]`) are strictly opt-in (`public_share_card_enabled`, default `false`) via a revocable/rotatable `share_token` and display only safe positive verified milestones.
  - **Cross-Service Isolation & Hard-Delete Compliance (`ADR-015`):** Cross-service reads from `academy_service`, `ai_service`, `reporting_service`, and `volunteer_service` go strictly over authenticated internal HTTP endpoints with graceful `source_availability` degradation (never fabricating zeros). Admin hard-delete (`delete_member`) cleans up all scorecard rows and nullifies `verified_by_member_id` references before deleting the member.
- **Canonical Docs & Code:**
  - `docs/design/MEMBER_SCORECARD_DESIGN.md`
  - `swimbuddz-backend/services/members_service/models/scorecard.py`
  - `swimbuddz-backend/services/members_service/services/scorecard_catalog.py`
  - `swimbuddz-backend/services/members_service/services/scorecard_service.py`
  - `swimbuddz-backend/services/members_service/routers/scorecard.py`
  - `swimbuddz-frontend/src/app/(member)/account/scorecard/page.tsx`
  - `swimbuddz-frontend/src/app/(public)/scorecard/[token]/page.tsx`

---

## ADR-027: Detachable Multi-Tenant Sales Agent Harness (`sales_agent_service`), Copilot Mode, Self-Hosted n8n & Langfuse Observability (29 November 2026)
- **Status:** Settled & Enforced (Nov 2026)
- **Context & Why:**
  - Automating SwimBuddz’s Instagram/WhatsApp sales conversations requires structured prospect memory, live server-owned pricing/schedule reads, strict commercial & safety policy gates, owner teaching via draft edits, versioned modular skills, and replayable evaluations—capabilities that outgrow visual n8n prompt nodes.
  - At the same time, running separate third-party infrastructure for a second stack on day one is unnecessary overhead, yet SwimBuddz must remain strictly **Tenant #1** so the harness can detach cleanly into a standalone multi-tenant product without a rewrite.
- **Decision & Non-Negotiable Invariants:**
  - **Detachable Microservice Core (`services/sales_agent_service`, port `8019`, queue `arq:sales_agent`):** Follows the `ledger_service` (`ADR-023`) isolation contract: zero Python imports from other `services/*`, zero database foreign keys to SwimBuddz tables, strict `sa_*` table prefix, independent Alembic version table (`alembic_version_sales_agent`), optional dedicated `SALES_AGENT_DATABASE_URL`, and `tenant_id` on every table from Migration #1.
  - **SwimBuddz as Tenant #1 via HTTP/MCP Tools (Read-Only + Deep Links):** Live Academy cohorts/tuition, Club locations/plans, and upcoming sessions are queried strictly via HTTP/MCP adapters configured per tenant—never hardcoded in `SKILL.md` and never read directly from other services’ DB tables. The agent never directly mutates bookings (`create_booking`) or confirms payments; it converts via tracked deep links.
  - **Replaceable `AgentRunner` Engine + Postgres Source of Truth:** The LLM/tool loop sits behind one narrow `AgentRunner` interface (default `litellm`, provider-agnostic); Postgres owns all conversation state, prospect memory, versioned `SKILL.md` playbooks, drafts, owner edits, and eval cases—never locked inside a vendor’s managed session store.
  - **Draft-and-Approve Copilot First + Deterministic Policy Gate:** Tenants default to `autonomy_mode = "copilot"` (100% owner review before Meta Send API dispatch) with an explicit per-intent `selective_auto` dial unlocked only when `confidence >= threshold` and zero policy flags trigger. Hard deterministic post-LLM checks enforce `ADR-002` (no unauthorized discounts), `ADR-003` (payment proof screenshot block—never confirm transfers in DM), `ADR-005` (Club Readiness Assessment gate), `ADR-007`/`ADR-018` (live location-specific tuition accuracy), `ADR-010` (no 1-on-1 promises at group pricing or invented durations), Meta’s 24-hour messaging window, 5-second Redis burst debouncing, and echo-based automatic human-takeover pause.
  - **Controlled Offline Learning (Production Never Self-Modifies):** Owner edits and historical SwimBuddz IG DMs feed `sa_eval_cases`; new `SKILL.md` versions are tested offline via deterministic + rubric evals and explicitly promoted/rolled back—never auto-rewritten in production.
  - **External Tooling & Alerts:** Self-hosted **n8n Community Edition** runs in Docker (`mem_limit: 512m`) at the outer edge receiving signed domain webhooks for external integrations (CRM, Sheets, Slack). **Langfuse Cloud Free Tier (Hobby)** provides trace/span/feedback observability via existing `LANGFUSE_*` env vars (0 MB VPS RAM). Operator draft alerts ship with **Email active (Brevo HTTPS)** and **Telegram Bot wired & dormant** (`SALES_AGENT_TELEGRAM_ENABLED=false`) ready to flip on later.
  - **Sales Copilot rollout correction (30 November 2026):** The SwimBuddz connector reaches Academy through the configured HTTP gateway. Compose supplies `http://gateway:8000` for the built-in tenant and resolves its legacy loopback or obsolete service address to that default. Academy exposes the same effective tuition and annual-membership policy used at enrollment, alongside the cohort’s post-graduation Club bridge. A bridge grants eligibility for paid Club sessions after graduation. Academy quote checks derive tuition and location exclusively from live cohort results. An empty or unavailable matching catalog cannot authorize a price or imply an intake. Bundled eval cases follow the same live price contract. Instagram drafts and dispatch use plain text. Langfuse trace export uses OpenTelemetry and keeps the existing Cloud project credentials.
  - **4-Layer Multi-Tenant Intelligence Stack & Universal MCP Standard (1 December 2026):**
    - **Layer 1 — Per-Tenant Knowledge Base (`sa_knowledge_docs` + `sa_knowledge_chunks`):** Stores Markdown/FAQ docs and safe SSRF-checked website URL imports per tenant with hybrid lexical + optional semantic embedding (`embedding_json`, portable across Postgres and SQLite with zero extension lock-in) exposed to every brand via the universal `search_knowledge_base` tool.
    - **Layer 2 — Universal MCP Tool Standard (`sa_mcp_servers`) + Expanded SwimBuddz Catalog Adapter:** **MCP (Model Context Protocol over Streamable HTTP JSON-RPC 2.0: `initialize`, `tools/list`, `tools/call`)** is the primary pluggable standard for connecting any brand's live catalog/booking systems (Shopify, Cal.com, self-hosted n8n MCP Server Trigger, or custom FastMCP servers) with zero harness code changes per brand. Tenant #1 (`swimbuddz`) retains a zero-ops built-in HTTP read adapter (`swimbuddz_http`) behind the exact same dynamic `CompositeToolRegistry`, expanded to live read-only access across **Academy Programs** (`/api/v1/academy/programs` — curriculum/descriptions/standard program tuition clearly distinguished from open cohort intakes), **Enrollable Cohorts** (`/api/v1/academy/cohorts/enrollable`), **Pools** (`/api/v1/pools`), **Club Plans** (`/api/v1/clubs/` + `/api/v1/clubs/plans` using `club_fee_kobo`), **Upcoming Sessions & Events** (`/api/v1/sessions` + `/api/v1/events`), and **Swimwear Store** (`/api/v1/store/products`).
    - **Layer 3 — Brand-Agnostic Skill Routing & Tenant-Configurable Guardrails:** `sa_tenants` stores `currency`, `timezone`, `brand_summary`, `link_destinations_json`, and `policy_config_json` so SwimBuddz-specific gates (`ADR-005` Club readiness, `ADR-010` 1-month cohort block) apply strictly via tenant policy config rather than hardcoded global Python rules, and skill selection scores each tenant's own skill titles/triggers dynamically.
    - **Layer 4 — Continuous Learning Loop (Dynamic Few-Shot Memory) & Multi-Brand Onboarding:** Each turn retrieves the top relevant owner-approved/edited replies (`sa_eval_cases` + approved `sa_drafts`) for that tenant as dynamic few-shot examples so owner edits compound immediately without model retraining or autonomous prompt rewrites. Operators switch tenants or onboard new brands directly in `/admin/sales-agent` via `X-Sales-Agent-Tenant-Id` (allowlisted in Gateway CORS).
- **Canonical Docs & Code:**
  - `docs/design/SALES_AGENT_HARNESS_DESIGN.md`
  - `swimbuddz-backend/services/sales_agent_service/`
  - `swimbuddz-frontend/src/app/(admin)/admin/sales-agent/page.tsx`

---

## ADR-028: Community Experiences Planning — Sheet for Decisions, Platform for Execution, Water-Anchored Mix (30 November 2026)
- **Status:** Settled (Nov 2026)
- **Context & Why:**
  - The community wanted to collect experiences across four geographic tiers (Lagos, Nigeria outside Lagos, Africa outside Nigeria, outside Africa). An external AI draft proposed a 100-idea spreadsheet, but only 16% of its ideas were water-based (15% in Lagos). It also had broken dashboard formulas, used a single ticket price, and had no swim-level gating, which left it disconnected from how the platform sells experiences.
  - SwimBuddz already has Community Events + Community Experience offerings (packages, ticketing, participants, waivers, attendance, Club-impact scheduling — `CLUB_EXPERIENCE_SCHEDULING.md`), so a second experiences system is unnecessary.
  - Water is what only SwimBuddz can offer safely. Dry-land experiences are still needed for non-swimmers, Academy beginners, +1 guests and "The Social" bucket (`COMMUNITY_EXPERIENCE_DESIGN.md`).
- **Decision & Non-Negotiable Invariants:**
  - **Sheet for decisions (3-workbook split), platform for execution:** Planning is split into three workbooks under `outputs/community-experiences-2027/` so volunteers are never overwhelmed: (1) **Volunteer Workbook** (`SwimBuddz_Experiences_Volunteers_2027.xlsx`, 3 tabs: Start Here, Active Research for the ~16 current items with owner slots, Suggest an Idea), (2) **Organiser Workbook** (`SwimBuddz_Experiences_Organisers_2027.xlsx`, focused ~40-idea Active Bank, Dashboard, Member Interest totals, Evaluation, 2027 Calendar, Budget, Platform Handoff, Execution, Review), and (3) **Ideas Archive** (`SwimBuddz_Experiences_Ideas_Archive.xlsx`, ~60 parked/2028+ ideas). Only **Approved** experiences are entered into the platform as Event(s) (dates, venue, logistics, costs) linked to one Experience offering (standard member / Club member / Club bundle / member-guest / public-guest prices, guest limit, capacity, purchase window, `club_impact`). Research-stage ideas never go into the platform.
  - **Water-anchored mix:** Target ≥60% (working range 60–70%) of the idea bank and of scheduled experiences to be `In-water` or `Water-adjacent`; 30–40% `Dry-land`. Every idea carries a water tag and a minimum swim level (`L0`–`L4`; thresholds confirmed by the Head Coach). Waivers never replace swim-level screening.
  - **Hard safety rules:** Safety gate is separate from the score; nothing is scheduled until it is Cleared. No ocean swimming on Lagos surf beaches (rip currents) outside an approved sheltered zone with a safety team. Lifejackets for everyone on boats/kayaks/SUP. Open-water ratios are set by the Head Coach in the risk assessment, with a pool fallback.
  - **Fits — does not override — the Annual Activity Calendar:** Experiences fill the existing Week-4 "Community Moment" slots, the October stroke-clinic slot and the single 2027 Community Excursion pilot (Sunday 21 November 2027, non-swimmer day + gated Club water track). Quarterly socials stay non-swimming. Club runs Saturdays, so experiences default to Sundays or Saturday evenings (`club_impact = separate`). A second out-of-Lagos trip in 2027 requires explicitly superseding the "one excursion pilot in 2027" rule; otherwise the first domestic trip is a 2028 candidate.
  - **Affordable before expensive:** Accessible/Standard local experiences come first. Cross-border trips start with ECOWAS road destinations (e.g. Benin) only after a successful domestic trip, via a licensed tour operator. Outside-Africa trips are research-only until demand and operations are proven.
  - **Pricing:** Every price class must be ≥ break-even (fixed + variable × turnout, + contingency, grossed up for payment fees) unless a subsidy decision is recorded. Capacity counts held + confirmed participants.
- **Canonical Docs & Code:**
  - `docs/community/EXPERIENCES_PLANNING.md`
  - `docs/community/ANNUAL_ACTIVITY_CALENDAR.md` (Community Excursion, monthly rhythm)
  - `swimbuddz-backend/docs/CLUB_EXPERIENCE_SCHEDULING.md`
  - `swimbuddz-backend/services/members_service/models/club.py` (`CommunityExperienceOffering`), `models/experience.py`
  - `swimbuddz-frontend/src/app/(admin)/admin/community/experiences/`, `.../community/events/`

---

## ADR-029: Internal Level 1 Coach Training Curriculum, SwimBuddz Beginner Method & V2 Syllabus Display Bridge (3 December 2026)
- **Status:** Implemented & Enforced (V2 Catalog Seed + Read-Only V2 Display Bridge Live; Cohort 0 Commercial/Schedule Parameters Open)
- **Context & Why:**
  - A single Lead Coach currently delivers Academy cohorts across Festac, Yaba, and Victoria Island—creating a single point of failure and capping growth—while embodying SwimBuddz's adult-learning and efficiency-first philosophy. Launching a separate public "Coach Training Institute" or inventing a competing 5-level coaching ladder would fragment focus and collide with the existing Grade 1–3 progression system (`COACH_OPERATIONS_FRAMEWORK.md`).
  - Classic textbook Total Immersion (TI) freestyle drills (*Zen Skate*, *SpearSwitch*, *2-beat kick*) assume intermediate swim comfort and overwhelm raw anxious adult beginners. SwimBuddz's proven Lagos beginner delivery uses structured adult scaffolding first (standing recovery, wall/kickboard/vertical flutter kick, 4-step quadrant side breathing) before transitioning into TI-aligned rotation and efficiency mechanics (center-snorkel 90° roll, extended-arm swap, bent-elbow "broken arm" pull finishing to thigh, high-elbow recovery, side-balance breathing).
  - Operationally, the V2 Competency Library (`ADR-010`) already allowed admins to compose reusable Drills, Lessons, Quizzes, Milestones, and Modules and stack them onto Programmes/Cohorts (`/admin/academy/curriculum-library`, `/admin/academy/requirements`), but (a) lacked SwimBuddz's actual Beginner Method and Coach Level 1 blocks in the seed catalog, and (b) public program pages (`/academy/programs/[slug]`), member program pages (`/account/academy/programs/[id]`), and student enrollment dashboards (`/account/academy/enrollments/[id]`) only displayed legacy V1 `ProgramCurriculum` / `Milestone` rows—forcing admins to duplicate every V2-built programme into V1.
- **Decision & Non-Negotiable Invariants:**
  - **Stage 1 Internal Pipeline Mapped to Grade 1–3:** Run coach training first as an internal standardization pipeline feeding directly into **Grade 1 Foundational Coach** (`COACH_OPERATIONS_FRAMEWORK.md`), with Educator/Assessor as endorsements on Grade 3. External B2B pool/school upskilling (Stage 2) and any public institute with external accreditation (Stage 3) follow only after internal cohorts prove consistent learner outcomes. Strictly separate *Certificate of Completion*, *SwimBuddz Level 1 Competency Certificate*, and *External Accredited Qualification*; internal safety lessons never replace mandatory external practical First Aid + CPR certification.
  - **4-Stage SwimBuddz Beginner Method & 5-Step Teach-Back Loop:** Standardize beginner coaching and Level 1 coach training around the 4 stages (`Comfort with the Water`, `Movement Foundations`, `Head Rotation`, `Body Rotation & Full Integration`) codified in `LEVEL_1_COACH_TRAINING_CURRICULUM.md`, delivered via the mandatory **5-Step Drill Delivery Loop (`WHY → SHOW → HEAR BACK → TRY → ONE-CUE`)**—no student pushes off until the coach has explained the physics *why*, demoed one focal point, and heard back from the student in their own words. Transitional head-up kickboard drills must explicitly teach the seesaw hip-drop trade-off.
  - **End-of-Class Register & Milestone Video Standards:** Coaches must verify and mark attendance exceptions (`Absent`, `Late`, `Excused`) before leaving deck (`ADR-004`), enforce walk-in/guest waiver gates (`ADR-006`), capture consented 10–20s waterline side clips directly to the Media Vault (`ADR-012`), apply camera-angle honesty (`ADR-013`), and write mandatory constructive rejection feedback + 1 remedial drill (`ADR-009`, `ADR-010`).
  - **Duration, Mid-Program Assistant Gate & Practicum Protection:** Level 1 comprises **12 × 2-hour classes** in **≤ 3 months** (never < 4 weeks; 8-week fast-track or 12-week weekly). Passing Class 5 clears **Supervised Deck Assisting** (relieving the Lead Coach without independent supervision); live micro-teaching (Classes 11–12) uses free *Intro-to-Water* clinics or disclosed practice groups (never disrupting full-paying Island cohorts); final Grade 1 sign-off requires joint Lead Coach + Founder assessment.
  - **Composable V2 Building-Block Catalog (`scripts/seed/academy_curriculum_v2.py` + `academy_curriculum_v2_blocks.py`):** Idempotently seeds 18 Beginner Method drills (`DRL-BEG-*`), 7 Beginner lessons (`LSN-BEG-*`), 4 Beginner milestones (`MS-BEG-*`), 4 stackable Beginner modules (`MOD-BEG-S1..S4`), plus 6 Coach L1 drills (`DRL-COACH-*`), 3 Coach quizzes (`QZ-COACH-*`), 5 Coach lessons (`LSN-COACH-*`), 3 Coach safety-gate milestones (`MS-COACH-L1-*`), 3 Coach modules (`MOD-COACH-L1-*`), and remedial drill links alongside existing `F1–F4, S1, A1` blocks. Admins can stack the exact same Beginner modules into *Student Beginner*, *Accelerated*, and *Level 1 Coach Certification* programmes in any sequence via `/admin/academy/requirements` (with auto-incrementing module order and track filter pills in `/admin/academy/curriculum-library`).
  - **Read-Only V2 Syllabus Display Bridge (`GET /api/v1/academy/programs/{program_id}/curriculum-v2` & Enriched `v2-plan`):**
    - `v2_syllabus.build_program_v2_syllabus` resolves a programme's stacked published V2 modules, lessons, ordered drills (with focal cues & steps), milestones, and quizzes in batched read-only queries without mutating legacy `StudentProgress`, graduation, or class balances.
    - Published programmes expose `/academy/programs/{program_id}/curriculum-v2` publicly; unpublished drafts return `404` to non-admins.
    - `GET /academy/competencies/enrollments/{enrollment_id}/v2-plan` additively returns `has_v2_syllabus` and stacked `modules` both before and after cohort freeze.
    - Public program pages (`/academy/programs/[slug]`), member program pages (`/account/academy/programs/[id]`), admin program detail (`/admin/academy/programs/[id]`), and enrolled learner views (`/account/academy/enrollments/[id]` via `LearnerV2PlanPanel` + `V2CurriculumView`) render the V2 modular syllabus automatically when present, falling back seamlessly to V1 weekly curricula and hiding the empty legacy milestone box on purely V2 programmes.
  - **In-App Progressive-Disclosure Guidance (`HelpTip` + `CurriculumGuideCard`) & Idempotent V2 Draft Pathway Seeder:**
    - Every Academy V2 admin surface (`/admin/academy`, `/admin/academy/curriculum-library`, `/admin/academy/requirements`, `/admin/academy/competencies`, `/admin/academy/programs/new`, `/admin/academy/programs/[id]`, `/admin/academy/cohorts/new`) pairs a collapsible, `localStorage`-persisted 3-tab Quick-Start Guide (`CurriculumGuideCard`) with portal-positioned, viewport-clamped, hover + tap-to-pin + Escape-accessible `ⓘ` info popovers (`HelpTip`) backed by centralized plain-English copy (`src/lib/academy/help-copy.ts`), so any new admin can author, stack, and freeze V2 curricula without external documentation.
    - `scripts/seed/academy_v2_draft_programs.py` idempotently seeds the 3 canonical stacked pathways (*Standard Adult Beginner Programme*, *Accelerated Beginner Programme*, and *Level 1 Coach Certification (12 Classes)*) strictly as unpublished **Drafts** (`is_published = False`) so admins review pricing, details, and stacked modules before clicking **Publish**—never mutating existing programmes or admin edits on re-run.
- **Canonical Docs & Code:**
  - `docs/academy/LEVEL_1_COACH_TRAINING_CURRICULUM.md`
  - `docs/academy/V2_CURRICULUM_ADMIN_GUIDE.md`
  - `swimbuddz-backend/scripts/seed/academy_curriculum_v2.py`
  - `swimbuddz-backend/scripts/seed/academy_curriculum_v2_blocks.py`
  - `swimbuddz-backend/scripts/seed/academy_v2_draft_programs.py`
  - `swimbuddz-backend/services/academy_service/services/v2_syllabus.py`
  - `swimbuddz-backend/services/academy_service/routers/programs.py` (`GET /programs/{program_id}/curriculum-v2`)
  - `swimbuddz-backend/services/academy_service/routers/competencies.py` (`GET /competencies/enrollments/{enrollment_id}/v2-plan`)
  - `swimbuddz-frontend/src/components/ui/HelpTip.tsx`
  - `swimbuddz-frontend/src/lib/academy/help-copy.ts`
  - `swimbuddz-frontend/src/components/academy/CurriculumGuideCard.tsx`
  - `swimbuddz-frontend/src/components/academy/V2CurriculumView.tsx`
  - `swimbuddz-frontend/src/components/academy/LearnerV2PlanPanel.tsx`
  - `swimbuddz-frontend/src/app/(public)/academy/programs/[slug]/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/academy/programs/[id]/page.tsx`
  - `swimbuddz-frontend/src/app/(member)/account/academy/enrollments/[id]/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/academy/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/academy/curriculum-library/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/academy/requirements/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/academy/competencies/page.tsx`

---

## ADR-030: Birthday Celebration Hardening, Admin Birthday Email Alerts & Unified Paystack Fee Pass-Through (3 December 2026)
- **Status:** Settled & Enforced (Dec 2026; explicitly supersedes Decision #12 in `docs/design/WALLET_SERVICE_DESIGN.md` regarding Paystack fee absorption on Bubble topups)
- **Context & Why:**
  - Production verification of the Dec 1, 2026 birthday cron revealed three real gaps: (1) a member had saved `date_of_birth = 2026-12-01` because the onboarding date picker lacked birth-year validation, causing `age = 0 < 18` to silently skip her birthday email; (2) the daily `birthday_admin_reminder` only created in-app notifications for `members.roles` containing `admin` (hitting only the unused `admin@admin.com` account while `contactugodaniels@gmail.com` received no email); and (3) the reminder's `action_url` pointed to `/admin/communications/birthdays`, which did not exist.
  - Meanwhile, SwimBuddz had absorbed ₦39,244.91 in Paystack fees across 103 settlement batches because `additional_charge_policies` had 0 active rows. Auditing all 14 `PaymentPurpose` flows before activating Paystack fee pass-through exposed four defects: (1) non-product intents (`session_booking`, `session_bundle`, `session_fee`, `ride_share`) ran `calculate_additional_charges` *before* subtracting `bubbles_to_apply` (charging Paystack fees even on 100%-Bubbles payments); (2) `gross_up` checked `waive_fixed_below_kobo` against the pre-fee subtotal instead of the grossed-up Paystack charge (under-collecting ₦100 between ₦2,463 and ₦2,499); (3) admin combined session links (`session_settlements.py`) omitted additional charges; and (4) `ledger_emit.py` credited the full grossed-up `payment.amount` to `bubbles_liability` / `deferred_revenue_*` / `revenue_*`, which would permanently overstate `bubbles_liability` on `wallet_topup` and inflate deferred/recognized revenue.
  - The owner explicitly directed: (a) add birth-year validation, keep sending branded birthday emails, and email daily admin birthday reminders (including `contactugodaniels@gmail.com`); (b) enable Paystack gross-up pass-through consistently across all payment types including `wallet_topup` (toggleable On/Off in `/admin/payment-charges`); and (c) surface a subtle, unobtrusive UX cue showing that Bank Transfer carries no extra processing fee whenever online payment carries one.
- **Decision & Non-Negotiable Invariants:**
  - **Realistic Birth-Date Validation:** Both `MemberProfileInput.date_of_birth` (`members_service`) and member onboarding (`CoreStep.tsx`) reject future dates, dates before `1900-01-01`, and birth dates less than 3 years before today, preventing accidental current-year DOB entries from breaking adult/minor classification and birthday emails.
  - **Dual-Channel Birthday Celebrations & Admin Email Alerts (`BIRTHDAY_NOTIFICATION_EMAILS`):** The daily `06:00 UTC` (`07:00 WAT`) birthday cron continues emailing adult opt-ins (`send_birthday_email`) and creating in-app `birthday` / `birthday_admin_reminder` notifications, and **additionally** sends a branded **Admin Birthday Reminder Email** (`send_birthday_admin_reminder_email`) to `settings.BIRTHDAY_NOTIFICATION_EMAILS` (default `["contactugodaniels@gmail.com"]`) plus valid non-placeholder admin roster emails (excluding `admin@admin.com`), linking to `/admin/communications/birthdays` (which displays Today's Birthdays with a 1-click WhatsApp shoutout copy, Upcoming 30-day birthdays, and missing/invalid DOBs).
  - **Never Use Paystack Dashboard "Customer Bears Fees" Toggle:** `payments_service/routers/webhooks.py` strictly verifies `amount_kobo == _to_kobo(payment.amount)`. All fee pass-through must be driven exclusively by SwimBuddz's `AdditionalChargePolicy` (`gross_up`, Nigerian local standard `1.5% + ₦100`, capped at `₦2,000`, `₦100` waived when grossed-up total `< ₦2,500`) so quotes, payment records, webhooks, refunds, and ledger entries agree to the exact kobo.
  - **Universal Bubbles-Before-Fees Ordering & Gross-Up Boundary Accuracy:** Across **all** checkout flows (`price_product_checkout`, `intent_creation.py`, `charges.py` preview, and `internal.py`), discounts and `bubbles_to_apply` are deducted *before* `calculate_additional_charges()`. Full-Bubbles checkouts (`cash == 0`) always incur `₦0` processing fee. In `gross_up` mode, `waive_fixed_below_kobo` is only applied when the fee-waived grossed-up total remains strictly `< waive_fixed_below_kobo`. Combined admin session links (`session_settlements.py`) apply `calculate_additional_charges` and validate `payment.amount == settlement.total_kobo + additional_charges_total_kobo`.
  - **Consistent Policy Across All Purposes Including `wallet_topup` + Ledger Fee-Recovery Split:** Supersedes `WALLET_SERVICE_DESIGN.md` Decision #12. `wallet_topup` follows the exact same configurable `AdditionalChargePolicy` pattern for `payment_method="paystack"` (while bank transfer remains ₦0). In `ledger_emit.py` (`build_post_kwargs`), whenever `0 < additional_charges_total_kobo < amount_kobo`, the credit side splits into `CR <purpose account> = amount - fee` (keeping `bubbles_liability`, `deferred_revenue_*`, and `revenue_*` exact) and `CR expense_psp_fees = fee` (contra-expense recovery offsetting Paystack's settlement fee debit).
  - **Transparent Fee Preview & Subtle Zero-Fee Bank Transfer Cue:** Session Booking, Session Bundles, Unpaid Session Settlement, Store Checkout, Wallet Topup (Member & Coach), Founding Members, Guest Pass, Experiences, and `/checkout` preview and display `"Online payment processing"` before redirecting to Paystack. Whenever online payment carries an active fee (`> 0`), `PaymentMethodChoice` and `/checkout` display a subtle muted footnote indicating bank transfer has no extra processing charge—automatically hiding whenever admin toggles Paystack fees off.
- **Canonical Docs & Code:**
  - `docs/design/WALLET_SERVICE_DESIGN.md`
  - `swimbuddz-backend/docs/CLUB_ONBOARDING_GUEST_PASSES_AND_CHARGES.md`
  - `swimbuddz-backend/docs/API_ENDPOINTS.md`
  - `swimbuddz-backend/libs/common/config.py` (`BIRTHDAY_NOTIFICATION_EMAILS`)
  - `swimbuddz-backend/services/members_service/schemas/member.py`
  - `swimbuddz-backend/services/members_service/routers/members/admin.py`
  - `swimbuddz-backend/services/communications_service/tasks/birthdays.py`
  - `swimbuddz-backend/services/communications_service/templates/birthdays.py`
  - `swimbuddz-backend/services/payments_service/services/additional_charges.py`
  - `swimbuddz-backend/services/payments_service/routers/charges.py`
  - `swimbuddz-backend/services/payments_service/routers/intents/intent_creation.py`
  - `swimbuddz-backend/services/payments_service/routers/session_settlements.py`
  - `swimbuddz-backend/services/payments_service/services/session_settlement.py`
  - `swimbuddz-backend/services/payments_service/services/ledger_emit.py`
  - `swimbuddz-frontend/src/app/(admin)/admin/communications/birthdays/page.tsx`
  - `swimbuddz-frontend/src/app/(admin)/admin/payment-charges/page.tsx`
  - `swimbuddz-frontend/src/components/checkout/PaymentMethodChoice.tsx`
  - `swimbuddz-frontend/src/lib/paymentCharges.ts`

---

## Template for Adding New Decisions

Whenever a new product, pricing, accounting, curriculum, or architectural decision is made during a conversation, append a new `ADR-XXX` entry using this structure:

```markdown
## ADR-XXX: <Short Title>
- **Status:** Settled & Enforced (<Month Year>)
- **Context & Why:** <Why was this discussed? What problem or edge case did simpler alternatives fail to solve?>
- **Decision & Non-Negotiable Invariants:** <Exact rules that code and future AI agents must preserve>
- **Canonical Docs & Code:** <Paths to runbooks, routers, models, and frontend pages>
```
