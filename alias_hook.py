#!/usr/bin/env python3
import email
from email import policy
from email.utils import formataddr, make_msgid, parseaddr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import traceback

# --- CONFIGURATION ---
HOST = "127.0.0.1"
PORT = 8088
TARGET_ACCOUNT = "realuser@mydomain.com"  # Exact SASL login / account name
TARGET_DOMAIN = "mydomain.com"
BEARER_TOKEN = "change-me-to-a-strong-random-token"

# Must match tag-catchall-inbound
TAG_PREFIX = "catchall"
TAG_DELIM = "~=~"

# Client-added headers to strip on all handled outbound messages (case-insensitive)
HEADERS_TO_STRIP = {
    "user-agent",
    "x-mailer",
    "x-originating-ip",
    "x-enigmail-version",
    "x-priority",
    "organization",
    "sender",
    "return-path",
    "message-id",
    "received",
}

# --- REGEXES ---
# Body "alias:<localpart>" matching for new messages
ALIAS_RE = re.compile(r"^\s*alias:([a-zA-Z0-9._+-]+)[ \t]*\r?\n?", re.IGNORECASE)
HTML_ALIAS_RE = re.compile(
    r"(^\s*(?:<(?:p|div|span|body|html)[^>]*>\s*)*)alias:([a-zA-Z0-9._+-]+)\s*(?:<br\s*/?>|</(?:p|div|span)>)?",
    re.IGNORECASE,
)

# Catchall tag matching in In-Reply-To and References
IN_REPLY_TO_TAG_RE = re.compile(
    rf"<{re.escape(TAG_PREFIX)}{re.escape(TAG_DELIM)}(.+?){re.escape(TAG_DELIM)}([^>]+)>"
)
NO_ORIG_REF_RE = re.compile(
    rf"^(.*)<{re.escape(TAG_PREFIX)}{re.escape(TAG_DELIM)}.+?{re.escape(TAG_DELIM)}no-orig-id@{re.escape(TARGET_DOMAIN)}>\s*(.*)$",
    re.DOTALL,
)
TAGGED_REF_RE = re.compile(
    rf"^(.*)<{re.escape(TAG_PREFIX)}{re.escape(TAG_DELIM)}.+?{re.escape(TAG_DELIM)}([^>]+)>(.*)$",
    re.DOTALL,
)

# RFC 5321 local-part quoting check
NEEDS_QUOTING_RE = re.compile(r"^\.|\.$|\.\.|[^a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]")


def format_rfc5321_address(local_part: str, domain: str) -> str:
    """Re-quote alias local-part if it contains dots at edges, '..', or non-atext chars."""
    if NEEDS_QUOTING_RE.search(local_part):
        escaped = local_part.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"@{domain}'
    return f"{local_part}@{domain}"


def format_from_header(orig_from: str, new_addr: str) -> str:
    """Preserve display name ONLY if present and not an email address."""
    display_name, _ = parseaddr(orig_from)
    display_name = display_name.strip()
    if display_name and "@" not in display_name:
        return formataddr((display_name, new_addr))
    return new_addr


def strip_alias_from_plain(text: str):
    match = ALIAS_RE.match(text)
    if not match:
        return None, text
    return match.group(1).lower(), text[match.end():]


def strip_alias_from_html(html: str):
    match = HTML_ALIAS_RE.search(html)
    if not match:
        return None, html
    alias_user = match.group(2).lower()
    cleaned = html[: match.start()] + match.group(1) + html[match.end():]
    return alias_user, cleaned


def strip_body_alias(raw_headers: list, raw_contents: str):
    header_blob = "".join(f"{name}:{val}" for name, val in raw_headers)
    full_raw = (header_blob + "\r\n" + raw_contents).encode("utf-8", errors="surrogateescape")
    msg = email.message_from_bytes(full_raw, policy=policy.default)

    found_alias = None

    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_maintype() != "text":
                continue
            subtype = part.get_content_subtype()
            charset = part.get_content_charset() or "utf-8"
            try:
                content = part.get_content()
            except Exception:
                continue

            if subtype == "plain":
                alias, new_content = strip_alias_from_plain(content)
                if alias:
                    found_alias = found_alias or alias
                    part.set_content(new_content, subtype="plain", charset=charset)
            elif subtype == "html":
                alias, new_content = strip_alias_from_html(content)
                if alias:
                    found_alias = found_alias or alias
                    part.set_content(new_content, subtype="html", charset=charset)
    else:
        subtype = msg.get_content_subtype()
        charset = msg.get_content_charset() or "utf-8"
        content = msg.get_content()
        if subtype == "html":
            alias, new_content = strip_alias_from_html(content)
        else:
            alias, new_content = strip_alias_from_plain(content)

        if alias:
            found_alias = alias
            msg.set_content(new_content, subtype=subtype, charset=charset)

    if not found_alias:
        return None, None

    serialized = msg.as_bytes(policy=policy.SMTP).decode("utf-8", errors="surrogateescape")
    _, _, new_body = serialized.partition("\r\n\r\n")
    return found_alias, new_body


def clean_references(refs_value: str) -> str:
    """Iteratively clean all tagged Message-IDs from References (up to 32 iterations)."""
    refs = refs_value
    for _ in range(32):
        m_no_orig = NO_ORIG_REF_RE.match(refs)
        if m_no_orig:
            refs = f"{m_no_orig.group(1)}{m_no_orig.group(2)}"
            continue
        m_tagged = TAGGED_REF_RE.match(refs)
        if m_tagged:
            refs = f"{m_tagged.group(1)}<{m_tagged.group(2)}>{m_tagged.group(3)}"
            continue
        break
    return refs.strip()


def build_header_counts(headers: list) -> dict:
    counts = {}
    for name, _ in headers:
        lower = name.lower()
        counts[lower] = counts.get(lower, 0) + 1
    return counts


def delete_all_occurrences(headers: list, target_lower: str, count: int) -> list:
    matching_names = [h[0] for h in headers if h[0].lower() == target_lower]
    return [
        {"type": "deleteHeader", "index": idx, "name": matching_names[idx - 1]}
        for idx in range(count, 0, -1)
    ]


class MtaHookHandler(BaseHTTPRequestHandler):
    def _send_json(self, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reject(self, reason: str):
        self._send_json({
            "action": "reject",
            "response": {
                "status": 550,
                "enhanced_status": "5.7.1",
                "message": reason,
            },
        })

    def do_POST(self):
        try:
            auth = self.headers.get("Authorization", "")
            if auth != f"Bearer {BEARER_TOKEN}":
                print(f"[AUTH FAIL] Invalid token header: {auth!r}", flush=True)
                self.send_response(401)
                self.end_headers()
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw_body)

            context = data.get("context", {})
            stage = context.get("stage")
            sasl_login = (context.get("sasl") or {}).get("login", "")

            if stage != "data" or sasl_login.lower() != TARGET_ACCOUNT.lower():
                self._send_json({"action": "accept"})
                return

            message = data.get("message") or {}
            headers = message.get("headers", [])
            contents = message.get("contents", "")
            header_counts = build_header_counts(headers)

            orig_from = next((v.strip() for k, v in headers if k.lower() == "from"), "")
            in_reply_to_vals = [v.strip() for k, v in headers if k.lower() == "in-reply-to"]

            # Base deletions: strip client-leaking headers
            modifications = []
            for name_lower, count in header_counts.items():
                if name_lower in HEADERS_TO_STRIP:
                    modifications.extend(delete_all_occurrences(headers, name_lower, count))

            # Add fresh sanitized Message-ID on TARGET_DOMAIN
            sanitized_msgid = make_msgid(domain=TARGET_DOMAIN)
            modifications.append({"type": "addHeader", "name": "Message-ID", "value": f" {sanitized_msgid}\r\n"})

            # ==================================================================
            # BRANCH 1: REPLY MESSAGE (In-Reply-To header is present -> Sieve logic)
            # ==================================================================
            if in_reply_to_vals:
                in_reply_to_joined = " ".join(in_reply_to_vals)
                tag_match = IN_REPLY_TO_TAG_RE.search(in_reply_to_joined)
                if not tag_match:
                    self._reject("Rejected: In-Reply-To missing catchall alias tag; refusing to leak real address")
                    return

                alias = tag_match.group(1)
                orig_id = tag_match.group(2)

                reply_addr = format_rfc5321_address(alias, TARGET_DOMAIN)
                new_from_header = format_from_header(orig_from, reply_addr)

                modifications.append({"type": "changeFrom", "value": reply_addr})
                if header_counts.get("from", 0) > 0:
                    modifications.append({"type": "changeHeader", "index": 1, "name": "From", "value": f" {new_from_header}\r\n"})
                else:
                    modifications.append({"type": "addHeader", "name": "From", "value": f" {new_from_header}\r\n"})

                # Strip Reply-To if it contains @TARGET_DOMAIN
                if header_counts.get("reply-to", 0) > 0:
                    reply_to_vals = [v for k, v in headers if k.lower() == "reply-to"]
                    if any(f"@{TARGET_DOMAIN.lower()}" in v.lower() for v in reply_to_vals):
                        modifications.extend(delete_all_occurrences(headers, "reply-to", header_counts["reply-to"]))

                # Restore original In-Reply-To (or delete if synthesized no-orig-id@domain)
                modifications.extend(delete_all_occurrences(headers, "in-reply-to", header_counts["in-reply-to"]))
                if orig_id.lower() != f"no-orig-id@{TARGET_DOMAIN.lower()}":
                    modifications.append({"type": "addHeader", "name": "In-Reply-To", "value": f" <{orig_id}>\r\n"})

                # Clean all tagged IDs out of References
                if header_counts.get("references", 0) > 0:
                    raw_refs = " ".join(v.strip() for k, v in headers if k.lower() == "references")
                    cleaned_refs = clean_references(raw_refs)
                    modifications.extend(delete_all_occurrences(headers, "references", header_counts["references"]))
                    if cleaned_refs:
                        modifications.append({"type": "addHeader", "name": "References", "value": f" {cleaned_refs}\r\n"})

                self._send_json({"action": "accept", "modifications": modifications})
                return

            # ==================================================================
            # BRANCH 2: NEW MESSAGE (No In-Reply-To -> require & strip body alias:)
            # ==================================================================
            found_alias, new_body = strip_body_alias(headers, contents)
            if not found_alias:
                self._reject("Rejected: first line of body must start with alias:<name>")
                return

            new_addr = format_rfc5321_address(found_alias, TARGET_DOMAIN)
            new_from_header = format_from_header(orig_from, new_addr)

            modifications.append({"type": "changeFrom", "value": new_addr})
            modifications.append({"type": "replaceContents", "value": new_body})

            if header_counts.get("from", 0) > 0:
                modifications.append({"type": "changeHeader", "index": 1, "name": "From", "value": f" {new_from_header}\r\n"})
            else:
                modifications.append({"type": "addHeader", "name": "From", "value": f" {new_from_header}\r\n"})

            if header_counts.get("reply-to", 0) > 0:
                modifications.append({"type": "changeHeader", "index": 1, "name": "Reply-To", "value": f" {new_addr}\r\n"})
            else:
                modifications.append({"type": "addHeader", "name": "Reply-To", "value": f" {new_addr}\r\n"})

            self._send_json({"action": "accept", "modifications": modifications})
        except Exception:
            traceback.print_exc()
            self.send_response(500)
            self.end_headers()

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), MtaHookHandler)
    print(f"Stalwart alias MTA hook listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()
