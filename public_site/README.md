# Public website pages

The landing pages served at `/` on each platform's own domain. Nginx serves them as static files from
`/var/www/nc-public-site/<domain>/index.html`; they are not part of the ERP and no module loads them.
A change here reaches the website only when the file is copied to that folder.
The pictures (`/i/`) and `site-brand.json` live on the server only.
