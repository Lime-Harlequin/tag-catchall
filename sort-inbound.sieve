require ["editheader", "fileinto", "mailbox", "variables"];

if allof (
    header :matches "X-Catchall-Folder" "*",
    not string :is "${1}" ""
) {
    set "target_folder" "${1}";
    deleteheader "X-Catchall-Folder";
    fileinto :create "${target_folder}";
    stop;
}