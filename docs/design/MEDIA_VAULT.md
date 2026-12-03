# Session Media Vault

The Media Vault is a private, session/date-scoped capture and review product.
It is deliberately separate from the public gallery.

## Data and access model

- Every vault belongs to exactly one session or event and records the capture
  date, venue, upload window, checklist, consent notice, storage limits and
  retention intent.
- `media` volunteer assignments become expiring `contributor` grants.
  `gallery_support` assignments become `curator` grants. Admins can sync these
  assignments, add/revoke per-vault grants, or assign a **standing curator
  grant** (`media_vault_standing_grants`) that automatically covers all active
  operational vaults (existing and future) while strictly excluding member-owned
  personal vaults (`owner_member_id IS NOT NULL`).
- An admin can create an expiring, revocable guest capability link. Only its
  SHA-256 hash is stored. The plaintext link is shown once.
- Originals live under `vaults/<date>/<vault-id>/originals/...` in the private
  bucket. Published items are server-side copied to
  `gallery/vaults/<vault-id>/...` in the public bucket after both editorial
  approval and consent clearance.

## Large-file upload contract

The API initiates S3 multipart uploads and returns a dynamically selected part
size that remains below S3's 10,000-part ceiling. The browser requests signed
part URLs in small windows, uploads three parts concurrently, records every
ETag, retries transient failures, persists resumable state locally, and calls
complete only after all parts succeed. The API then performs `HeadObject` and
accepts the file only when its exact byte length matches the declaration.

The API process never receives or buffers the original bytes. HEIC, HEIF, MOV,
MP4, M4V and normal phone image/video formats are accepted. The original object
is immutable from the product's perspective and is never replaced or
transcoded. After upload, a bounded media worker automatically prepares a
browser-ready H.264/AAC review proxy and thumbnail under `vault-derivatives/`.
The original remains untouched. A cron backfill queues at most one missing
historical video preview at a time, with bounded retries. Curators may still
request a manual rebuild for a broken proxy. This does not publish or change
any access permissions.

## Review, consent and publication

Curators can filter, search, sort, rate, shortlist, approve/reject, mark consent
clear/restricted, add/remove labels without overwriting existing tags, record
curator `review_notes`, tag featured swimmers, manage member visibility and
individual sharing on approved + consent-cleared items, cut clips (exempt from
the member daily limit) and save trimmed clips back into the vault without
altering the immutable original, upload edited cuts outside the 72-hour
contributor window, flag sample-fingerprint duplicate candidates, request review
previews, download originals, build and download asynchronous ZIP / Social 4:5
exports, and publish approved/consent-cleared selections. Destructive S3
deletion, vault settings/retention, and access grant management remain
admin-only. Takedown requests immediately set the
source item to `takedown` consent status so it cannot pass publication checks.
Original ZIP exports stream through a bounded-memory multipart writer directly
into S3, so archive size is not limited by media-worker container disk.

### Curator handoff to the social team

1. Open **Media Curator → Assigned Vaults** from the sidebar (or `/account/media-vault?view=assignments`). Filter to **Needs review** or **Has media** (and optionally filter by Academy/Club/Community or location such as Yaba).
2. Click any video or photo to open the in-player lightbox (or click **Prepare N previews** in the toolbar to queue fresh raw videos in the background — server-side preview transcoding keeps running even if you close the player or leave the page). Use **Previous / Next** (or arrow keys) to triage rapidly: **Shortlist**, **Approve**, **Consent clear**, **Restrict**, search or create custom **Tags**, and save **Curator Notes** (e.g., suggested Reel captions or timestamps).
3. To cut a clip in-browser, click **Cut video / Save clip**, dial in any duration (no 90s cap for curators — even 40+ min footage is supported) using millisecond-granular sliders (`0.01s` step + frame nudges), editable `MM:SS.dd` / `HH:MM:SS.dd` timestamp inputs, or sub-second **Set Start / Set End** playhead capture, preview the range, optionally type custom tags, pick the destination (**Add to this vault** vs **Download only**), and click **Cut & Save Clip** / **Cut & Download Clip**. Edited videos can also be uploaded directly via **Upload / Add Edits** even after the 72-hour upload window closes.
4. For member access, set **Visibility** (`Session attendees` or `Selected members`), **Tag swimmers** featured in the footage, or **Share with member** on approved, consent-cleared items.
5. For social media handoff, filter by **Ready for Social** (approved + consent cleared), select picks, click **Build ZIP** or **Social 4:5**, and download the finished bundle from the **Exports** tab (or let the social handler browse approved/cleared picks with your notes directly). **Publish** copies approved + cleared originals into the public SwimBuddz gallery.

## Transfer ledger

`media_transfer_logs` records actor, vault, object/export, direction, transfer
type, delivery method, time, IP/user-agent, authorized bytes, completed bytes
and measurement source.

- Upload completion is measured by S3 `HeadObject`, so its byte count is exact.
- Presigned download authorization is exact as a maximum and always recorded.
- A browser completion callback can populate completed download bytes, but it
  cannot be treated as billing-grade because a signed S3 request bypasses the
  application. The scheduled media worker ingests S3 server access logs,
  deduplicates AWS request IDs and updates matched ledger rows with
  `measurement_source=s3_access_log` and the actual response bytes.

The dashboard shows reconciled bytes and pending authorized estimates. S3
server access logs are best-effort, so AWS Billing/Cost and Usage Reports remain
authoritative and one vault's usage is not presented as the account-wide
allowance total.

## Production setup

1. Set `STORAGE_BACKEND=s3`, both bucket names and the AWS region.
2. Apply `docs/operations/media-vault-private-bucket-cors.json` to the private
   bucket. `ETag` must remain in `ExposeHeaders` for multipart completion.
3. Adapt the IAM policy placeholders to the production bucket names and attach
   it to the media service/worker identity.
4. Apply the lifecycle file. It only clears stale multipart uploads and
   generated exports/derivatives; it does not delete originals.
5. Follow `docs/operations/MEDIA_VAULT_BANDWIDTH_RECONCILIATION.md` to provision
   the dedicated access-log bucket and enable logging on the private bucket.
6. Keep S3 Block Public Access enabled on both private buckets.
7. Run the media Alembic migration.
8. Deploy/restart both `media-service` and `media-worker`.
9. Test with an iPhone HEIC photo and a multi-part MOV file from each production
   frontend origin.

Private CloudFront delivery is optional. Do not reuse a public distribution for
private originals. It needs Origin Access Control, a trusted key group and
signed URLs/cookies. Setting the three `MEDIA_PRIVATE_CLOUDFRONT_*` variables
activates signed CloudFront downloads; S3 presigned downloads remain the
default.
