/** @odoo-module **/
// The one way an e-mail's body is shown (the sent e-mails and the mail workspace): a sandboxed frame without scripts,
// remote images only on demand (they are tracking beacons), links without a handle on this window.

/** Our own sent e-mails: the pictures this workspace hosts are not remote. */
function ownPictures(html) {
    const origin = window.location.origin.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return html.replace(new RegExp(`data-nc-remote-src=(["'])(?=${origin}/)`, "g"), "src=$1");
}

export function hasRemoteImages(body, own = false) {
    return /data-nc-remote-src=/.test(own ? ownPictures(body || "") : body || "");
}

export function emailFrameDoc(body, { showRemote = false, own = false } = {}) {
    let html = own ? ownPictures(body || "") : body || "";
    if (showRemote) {
        html = html.replace(/data-nc-remote-src=/g, "src=");
    }
    // a link opened from an e-mail never gets a handle on this window, nor learns where it came from
    html = html.replace(/<a\b/gi, '<a rel="noopener noreferrer"');
    const dir = document.documentElement.dir || "ltr";
    const images = `data: cid:${own ? " " + window.location.origin : ""}${showRemote ? " https: http:" : ""}`;
    return `<!DOCTYPE html><html dir="${dir}"><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src ${images}; style-src 'unsafe-inline'">
<base target="_blank"><style>body{font-family:system-ui,sans-serif;font-size:14px;margin:8px;word-wrap:break-word}
img{max-width:100%;height:auto}</style></head><body>${html}</body></html>`;
}
