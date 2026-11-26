require ["editheader", "regex", "variables", "vnd.stalwart.expressions", "vnd.stalwart.while"];

# ==============================================================================
# CONFIGURATION — Must match tag-catchall-inbound
# ==============================================================================
set :lower "domain"     "yourdomain.com"; # Your domain name
set        "tag_prefix" "catchall";       # Identifier prefix embedded in Message-IDs
set        "tag_delim"  "~=~";            # Delimiter separating tag parts
# ==============================================================================

# 1. Check if In-Reply-To contains our <tag_prefix~=~alias~=~orig_id> marker
if header :regex "In-Reply-To" "<${tag_prefix}${tag_delim}(.+?)${tag_delim}([^>]+)>" {
    set "alias" "${1}";
    set "orig_id" "${2}";

    # 2. Re-quote alias if it contains characters requiring RFC 5321 quoting
    #    (leading/trailing dot, consecutive dots '..', or any non-atext character such as '@')
    if anyof (
        string :regex "${alias}" "^\\.",
        string :regex "${alias}" "\\.$",
        string :regex "${alias}" "\\.\\.",
        string :regex "${alias}" "[^a-z0-9.!#$%&'*+/=?^_`{|}~-]"
    ) {
        set "reply_addr" "\"${alias}\"@${domain}";
    } else {
        set "reply_addr" "${alias}@${domain}";
    }

    # 3. Rewrite the From header (preserving display name ONLY if it is not an email address)
    if allof (
        header :regex "From" "^\\s*(.+?)\\s*<[^>]+>\\s*$",
        not string :contains "${1}" "@"
    ) {
        set "display_name" "${1}";
        deleteheader "From";
        addheader "From" "${display_name} <${reply_addr}>";
    } else {
        deleteheader "From";
        addheader "From" "${reply_addr}";
    }

    # 4. Strip Reply-To (if populated with your domain) and submission Received headers
    #    (Prevents direct-delivery Received headers from leaking authenticated_as or client IP)
    if header :contains "Reply-To" "@${domain}" {
        deleteheader "Reply-To";
    }
    deleteheader "Received";

    # 5. Restore original In-Reply-To (or delete it if synthesized for a Message-ID-less email)
    deleteheader "In-Reply-To";
    if not string :is "${orig_id}" "no-orig-id@${domain}" {
        addheader "In-Reply-To" "<${orig_id}>";
    }

    # 6. Loop: Clean ALL tagged IDs out of References (handles long multi-reply threads)
    if header :matches "References" "*" {
        set "refs" "${1}";
        let "iter" "0";
        while "iter < 32" {
            if string :regex "${refs}" "^(.*)<${tag_prefix}${tag_delim}.+?${tag_delim}no-orig-id@${domain}>\\s*(.*)$" {
                set "refs" "${1}${2}";
                let "iter" "iter + 1";
            } elsif string :regex "${refs}" "^(.*)<${tag_prefix}${tag_delim}.+?${tag_delim}([^>]+)>(.*)$" {
                set "refs" "${1}<${2}>${3}";
                let "iter" "iter + 1";
            } else {
                let "iter" "32";
            }
        }
        deleteheader "References";
        if not string :regex "${refs}" "^\\s*$" {
            addheader "References" "${refs}";
        }
    }
}