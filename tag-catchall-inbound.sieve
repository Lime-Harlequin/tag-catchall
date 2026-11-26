require ["editheader", "envelope", "envelope-dsn", "regex", "variables", "vnd.stalwart.expressions", "vnd.stalwart.while"];

# ==============================================================================
# CONFIGURATION — Edit these variables for your catch-all account and domain
# ==============================================================================
set :lower "catchall_addr"  "catchall@yourdomain.com"; # Full catch-all mailbox address
set        "folder_prefix"  "Inbox";                 # Parent folder (use "" for top-level folders)
set        "tag_prefix"     "catchall";              # Identifier prefix embedded in Message-IDs
set        "tag_delim"      "~=~";                   # Delimiter separating tag parts
set        "routing_header" "X-Catchall-Folder";     # Internal header passed to user script
# ==============================================================================

# 0. Security: Always strip any incoming spoofed routing header from external senders
deleteheader "${routing_header}";

# 1. Derive catchall_local and domain automatically from catchall_addr
set "catchall_local" "";
set "domain" "";
if string :regex "${catchall_addr}" "^(.+)@([^@]+)$" {
    set "catchall_local" "${1}";
    set "domain" "${2}";
}

# 2. Only process messages carrying an RFC 6009 ORCPT original recipient
if allof (
    not string :is "${domain}" "",
    envelope :matches "orcpt" "rfc822;*"
) {
    set "raw_addr" "${1}";

    # 3. Extract the local-part greedily up to the LAST '@' and capture the domain
    #    (Handles quoted local-parts containing '@' like "john@doe"@domain.com)
    if string :regex "${raw_addr}" "^(.+)@[^@]+$" {
        set :lower "full_alias" "${1}";
        set :lower "rcpt_domain" "${2}";

        # 4. Only proceed if the ORCPT domain matches our configured catch-all domain
        if string :is "${rcpt_domain}" "${domain}" {

            # 5. Strip surrounding double quotes if the local-part was a quoted-string
            if string :regex "${full_alias}" "^\"(.+)\"$" {
                set "full_alias" "${1}";
            }

            # 6. Loop: Strip ALL characters that would break <Message-ID> headers (spaces, <, >, ", \)
            let "iter" "0";
            while "iter < 32" {
                if string :regex "${full_alias}" "^(.*)[\"><\\\\ ](.*)$" {
                    set "full_alias" "${1}${2}";
                    let "iter" "iter + 1";
                } else {
                    let "iter" "32";
                }
            }

            # 7. Extract the parent alias before any "+" subaddress tag
            if string :matches "${full_alias}" "*+*" {
                set "base_alias" "${1}";
            } else {
                set "base_alias" "${full_alias}";
            }

            # 8. Loop: Build folder_alias by stripping ALL non-alphanumeric characters
            #    (Handles unlimited slashes, dots, symbols, etc., leaving strictly a-z and 0-9)
            set "folder_alias" "${base_alias}";
            let "iter" "0";
            while "iter < 64" {
                if string :regex "${folder_alias}" "^(.*)[^a-z0-9](.*)$" {
                    set "folder_alias" "${1}${2}";
                    let "iter" "iter + 1";
                } else {
                    let "iter" "64";
                }
            }

            # 9. Normalize catchall_local to alphanumeric for an exact guard comparison
            set "clean_catchall" "${catchall_local}";
            let "iter" "0";
            while "iter < 64" {
                if string :regex "${clean_catchall}" "^(.*)[^a-z0-9](.*)$" {
                    set "clean_catchall" "${1}${2}";
                    let "iter" "iter + 1";
                } else {
                    let "iter" "64";
                }
            }

            # 10. Proceed if folder_alias is non-empty and is NOT the catch-all mailbox itself
            if allof (
                not string :is "${folder_alias}" "",
                not string :is "${folder_alias}" "${clean_catchall}"
            ) {
                # Rewrite Message-ID to embed full_alias (including +subaddress & symbols),
                # or synthesize a fallback Message-ID if none was present
                if header :regex "Message-ID" "<([^>]+)>" {
                    set "orig_id" "${1}";
                    deleteheader "Message-ID";
                    addheader "Message-ID" "<${tag_prefix}${tag_delim}${full_alias}${tag_delim}${orig_id}>";
                } else {
                    addheader "Message-ID" "<${tag_prefix}${tag_delim}${full_alias}${tag_delim}no-orig-id@${domain}>";
                }

                # Stamp the sanitized target folder path for the user delivery script
                if string :is "${folder_prefix}" "" {
                    addheader "${routing_header}" "${folder_alias}";
                } else {
                    addheader "${routing_header}" "${folder_prefix}/${folder_alias}";
                }
            }
        }
    }
}