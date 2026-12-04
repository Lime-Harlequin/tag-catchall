# tag-catchall

A client-agnostic Sieve and Python MTA Hook solution for **Stalwart Mail Server (1.1.1+)** that automatically sorts incoming catch-all emails into dedicated IMAP folders while transparently rewriting both outbound replies and new outbound messages—keeping your underlying catch-all mailbox address completely hidden across headers and envelopes without requiring mail-client plugins or manual identities.

---

## How It Works

Because email clients discard custom headers (`X-*`) when creating a reply—while reliably preserving `Message-ID` inside `In-Reply-To` and `References`—this setup uses a three-component pipeline:

1. **`tag-catchall-inbound` (System Sieve Script — SMTP `DATA` Stage):**
   * Intercepts incoming catch-all mail via Stalwart 1.1.1's RFC 6009 `ORCPT` parameter (`rfc822;alias@yourdomain.com`).
   * Embeds the full original recipient (including any `+subaddress` and RFC punctuation) into the incoming `Message-ID` header (`<catchall~=~alias+tag~=~original-id>`), or synthesizes a fallback `Message-ID` if missing.
   * Strips all non-alphanumeric characters to generate a safe folder name and stamps a tamper-proof `X-Catchall-Folder` routing header.
2. **`sort-inbound` (User Sieve Script — Catch-All Mailbox):**
   * Reads `X-Catchall-Folder`, removes the internal routing header, and files the message into `Inbox/<sanitized_alias>`.
3. **`alias_hook.py` (Python MTA Hook — SMTP/JMAP `DATA` Stage):**
   * Intercepts all outbound messages sent from your catch-all account across IMAP/SMTP, JMAP, and Webmail.
   * **Reply Branch (`In-Reply-To` header present):** Extracts the original alias from the `<catchall~=~alias~=~orig_id>` marker, re-quotes it if required by RFC 5321, updates the SMTP envelope `MAIL FROM` and `From:` header, strips leaked `Reply-To:` and client-identifying headers (`User-Agent`, `X-Mailer`, `Received`, client `Message-ID`), generates a sanitized `@yourdomain.com` `Message-ID`, and restores clean `In-Reply-To` and `References` headers across single and multi-reply threads. Rejects with `550` if `In-Reply-To` lacks a valid catch-all tag.
   * **New Message Branch (no `In-Reply-To` header):** Requires `alias:<name>` on the first line of the message body, strips that line from both `text/plain` and `text/html` MIME parts, rewrites `MAIL FROM`, `From:`, and `Reply-To:` to `<name>@yourdomain.com`, sanitizes `Message-ID` and client headers, or rejects with `550` if `alias:<name>` is missing (preventing accidental leaks of your real mailbox address).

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
2. Ensure `editheader` is permitted for both system and user scripts, and that `Message-ID` and `X-Catchall-Folder` are not blocked under restricted headers.

### 3. Suppress Submission `Received:` Headers (`DATA` Stage)
1. Go to **Settings › MTA › Session › DATA Stage** (`session.data.addReceivedHeader`).
2. Ensure `Received:` headers are only added on inbound port 25 connections (so authenticated port 465/587/JMAP submissions do not log `Authenticated sender: catchall@yourdomain.com` or your client IP):
   * **If:** `local_port == 25`
     **Then:** `true`
   * **Else:** `false`
*(Note: Because `alias_hook.py` dynamically rewrites the SMTP envelope `MAIL FROM` via `changeFrom` on every outbound email, you do not need a static `MAIL FROM` rewrite rule.)*

---

## Step 1: Create the User Delivery Script (`sort-inbound`)

Log into the catch-all mailbox's user portal and save sort-inbound.sieve as **`sort-inbound`** (no server reload is needed for user scripts)
Logout

---

## Step 2: Create the Inbound System Sieve Script (`tag-catchall-inbound`)

Login as the system administrator
1. Navigate to **Settings › Sieve › System Scripts**.
2. Save tag-catchall-inbound**`tag-catchall-inbound`**, update `catchall_addr` in the configuration block, and set **Active** (`isActive`) to **true**.

---

## Step 3: Attach the Inbound Sieve Script to the SMTP `DATA` Stage & Reload

1. Go to **Settings › MTA › Session › DATA Stage** (`session.data.script`).
2. Configure the conditional rule so unauthenticated inbound mail runs `tag-catchall-inbound` (outbound mail from your catch-all account is handled by the Python MTA hook in Step 3):
   * **If:** `is_empty(authenticated_as)`
     **Then:** `'tag-catchall-inbound'`
   * **Else:** `false`
3. **Important:** Click **Reload** in the Stalwart WebUI(Management > Actions > Server Settings > Execute) so Stalwart compiles `tag-catchall-inbound` into memory.

---

## Step 4: Install & Configure the Outbound Python MTA Hook (`alias_hook.py`)

Make sure python is installed, (on ubuntu)
```bash
sudo apt update
sudo apt install python3 python3-pip python3-venv
python3 --version
```

1. Save `alias_hook.py`
Save alias_hook.py to `/usr/local/bin/alias_hook.py` and set `TARGET_ACCOUNT`, `TARGET_DOMAIN`, `PORT`, and `BEARER_TOKEN` in the configuration block at the top.

Set permissions and verify syntax:
```bash
sudo chmod 755 /usr/local/bin/alias_hook.py
sudo python3 -m py_compile /usr/local/bin/alias_hook.py
```

2. Create & Start the `systemd` Service
Save stalwart-alias-hook.service to `/etc/systemd/system/stalwart-alias-hook.service`:

Enable and start the service:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now stalwart-alias-hook
sudo systemctl status stalwart-alias-hook
```

### 3. Register the MTA Hook in Stalwart
1. Go to **Settings › MTA › Filters › MTA Hooks** and add a new hook:
   * **URL:** `http://127.0.0.1:8097/`
   * **Stages:** Enable **`data` only** (leave `connect`, `ehlo`, `mail`, `rcpt` disabled).
   * **Enable expression:** `authenticated_as == 'catchall@yourdomain.com'`
   * **Authentication:** **Bearer**, matching `BEARER_TOKEN` in `alias_hook.py`.
   * **Temp Fail on Error (`tempFailOnError`):** `true` (ensures Stalwart defers with `451` rather than leaking your real address if the hook service is temporarily unavailable).
   * **Timeout:** `5000` (ms).
   * **Max Response Size:** Increase if you send large attachments (e.g., `52428800` for 50 MB) because `replaceContents` returns the rewritten body in the JSON response.
2. Click **Reload** (Management > Actions > Server Settings > Execute) in the Stalwart WebUI.

---

## Usage & Operational Notes
* **Replying to Inbound Catch-All Mail:** Simply hit Reply in any IMAP/SMTP, JMAP, or Webmail client. `alias_hook.py` detects `In-Reply-To`, extracts the original alias, rewrites `MAIL FROM` and `From:`, sanitizes client headers and `Message-ID`, and restores clean threading headers.
* **Composing New Outbound Mail:** Start the very first line of the email body with `alias:<name>` (for example, `alias:shopping`). `alias_hook.py` strips that line from both `text/plain` and `text/html` parts and sends the message from `<name>@yourdomain.com`. If `alias:<name>` is omitted on a new message, the hook rejects the send with `550 5.7.1` so your real address never leaks.
* **Client Signatures & Display Names:** Ensure your email client's signature and display name do not contain your real catch-all address or real name if full anonymity is required.
* **Multi-Recipient Inbound Mail:** If a single external email addresses two different catch-all aliases on your domain in the same SMTP transaction (`To: a@yourdomain.com, CC: b@yourdomain.com`), the `DATA` stage processes the shared message once and routes it using the first matched `ORCPT`.
* **Forwarded `.eml` Attachments:** Because incoming `Message-ID` headers are modified before local storage, forwarding an incoming message as a raw `.eml` attachment invalidates the original sender's DKIM signature on the attached file (normal replies and inline forwards are unaffected).
