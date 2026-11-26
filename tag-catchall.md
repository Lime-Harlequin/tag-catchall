# Transparent Catch-All Folder Sorting & Reply Masking for Stalwart Mail Server (v1.1.1+)

A client-agnostic Sieve solution for **Stalwart Mail Server (1.1.1+)** that automatically sorts incoming catch-all emails into dedicated IMAP folders while transparently rewriting outbound replies so they appear to come from the original disposable alias—keeping your underlying catch-all mailbox address completely hidden across headers and envelopes without requiring mail-client plugins or manual identities.

---

## How It Works

Because email clients discard custom headers (`X-*`) when creating a reply—while reliably preserving `Message-ID` inside `In-Reply-To` and `References`—this setup uses a three-script pipeline:

1. **`tag-catchall-inbound` (System Script — SMTP `DATA` Stage):**
   * Intercepts incoming catch-all mail via Stalwart 1.1.1's RFC 6009 `ORCPT` parameter (`rfc822;alias@yourdomain.com`).
   * Embeds the full original recipient (including any `+subaddress` and RFC punctuation) into the incoming `Message-ID` header (`<catchall~=~alias+tag~=~original-id>`), or synthesizes a fallback `Message-ID` if missing.
   * Strips all non-alphanumeric characters to generate a safe folder name and stamps a tamper-proof `X-Catchall-Folder` routing header.
2. **`sort-inbound` (User Script — Catch-All Mailbox):**
   * Reads `X-Catchall-Folder`, removes the internal routing header, and files the message into `Inbox/<sanitized_alias>`.
3. **`tag-catchall-outbound` (System Script — SMTP `DATA` Stage):**
   * Intercepts replies sent from your catch-all account by inspecting `In-Reply-To`.
   * Extracts the original alias, re-quotes it if required by RFC 5321, replaces `From:` (and strips leaked `Reply-To:` and submission `Received:` headers), and restores clean `In-Reply-To` and `References` headers across single and multi-reply threads.

---

## Prerequisites & Stalwart Configuration

### 1. Allow Sending From Catch-All Aliases (`AUTH` Stage)
By default, Stalwart rejects outbound mail if `From:` does not match your account's primary address or registered aliases.
1. Go to **Settings › MTA › Session › AUTH Stage**.
2. Modify **Must match Sender** (`mustMatchSender`) to exempt your catch-all account:
   * **If:** `authenticated_as == 'catchall@yourdomain.com'`
   * **Then:** `false`

### 2. Verify Sieve Permissions
1. Go to **Settings › Sieve › General**.
2. Ensure `editheader` is permitted for both system and user scripts, and that `Message-ID`, `In-Reply-To`, `References`, `From`, `Reply-To`, and `Received` are not blocked under restricted headers.

### 3. Masking `Return-Path` & Submission `Received:` Headers (Direct Delivery vs. Relay)
* **If using an outbound SMTP relay** (e.g., SendGrid, Postmark, Amazon SES, Mailgun): Your relay automatically overwrites `MAIL FROM` with a VERP tracking address on your verified sending subdomain and strips internal `Received:` hops before final delivery. No extra `MAIL FROM` rewrite is needed.
* **If delivering directly without a relay:**
  1. **Mask `Return-Path` (`MAIL FROM` Stage):** Go to **Settings › MTA › Session › MAIL FROM Stage** (`session.mail.rewrite`) and rewrite the envelope sender to a static bounce alias so `Return-Path` never exposes your catch-all address (and passes aligned SPF/DMARC):
     * **If:** `authenticated_as == 'catchall@yourdomain.com'`
       **Then:** `'bounces@yourdomain.com'`
     * **Else:** `false`
  2. **Suppress Submission `Received:` Headers (`DATA` Stage):** Go to **Settings › MTA › Session › DATA Stage** (`session.data.addReceivedHeader`) and ensure `Received:` headers are only added on inbound port 25 connections (so authenticated port 465/587/JMAP submissions do not log `Authenticated sender: catchall@yourdomain.com` or your client IP):
     * **If:** `local_port == 25`
       **Then:** `true`
     * **Else:** `false`

---

## Step 1: Create the Inbound System Script (`tag-catchall-inbound`)

1. Navigate to **Settings › Sieve › System Scripts**.
2. Create a new script named **`tag-catchall-inbound`**, update `catchall_addr` in the configuration block, and set **Active** (`isActive`) to **true**.

---

## Step 2: Create the Outbound System Script (`tag-catchall-outbound`)

1. In **Settings › Sieve › System Scripts**, create a second script named **`tag-catchall-outbound`**.
2. Update `domain` to match Step 1 and set **Active** (`isActive`) to **true**.

---

## Step 3: Attach System Scripts to the SMTP `DATA` Stage & Reload

1. Go to **Settings › MTA › Session › DATA Stage** (`session.data.script`).
2. Configure the conditional rules so outbound mail from your catch-all account runs `tag-catchall-outbound`, unauthenticated inbound mail runs `tag-catchall-inbound`, and all other sessions skip both scripts:
   * **If:** `authenticated_as == 'catchall@yourdomain.com'`
     **Then:** `'tag-catchall-outbound'`
   * **Else If:** `is_empty(authenticated_as)`
     **Then:** `'tag-catchall-inbound'`
   * **Else:** `false`
   *(Note: In Stalwart 1.1.1+, the built-in spam filter runs natively before `session.data.script` via `enableSpamFilter`, so you do not need to wrap or include any spam script here.)*
3. **Important:** Click **Reload** in the Stalwart WebUI. Stalwart compiles System Sieve scripts into memory only on startup or configuration reload; saving edits without clicking **Reload** leaves the previous bytecode active.

---

## Step 4: Create the User Delivery Script (`sort-inbound`)

Log into the catch-all mailbox's user portal (or upload via ManageSieve) and save the following User Script as **`sort-inbound`** (no server reload is needed for user scripts).
---

## Known Limitations & Operational Notes
* **Replies Only:** Works automatically on replies to received messages (via `In-Reply-To`). Composing a brand-new email from scratch requires selecting or typing the desired sender address in your client.
* **Client Body & Non-Standard Responses:** Sieve modifies message headers and envelopes, not message bodies. Ensure your email client's signature does not contain your catch-all address, and be aware that read receipts (MDNs) and calendar invite responses (`.ics` iTIP replies) do not use standard `In-Reply-To` headers and will send from your default account address.
* **Multi-Recipient Inbound Mail:** If a single external email addresses two different catch-all aliases on your domain in the same SMTP transaction (`To: a@yourdomain.com, CC: b@yourdomain.com`), the `DATA` stage processes the shared message once and routes it using the first matched `ORCPT`.
* **Forwarded `.eml` Attachments:** Because incoming `Message-ID` headers are modified before local storage, forwarding an incoming message as a raw `.eml` attachment invalidates the original sender's DKIM signature on the attached file (normal replies and inline forwards are unaffected).
