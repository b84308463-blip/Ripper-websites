# Site Ripper

Site Ripper is a Python GUI tool that crawls a website and saves its pages, stylesheets, scripts, and images to a local folder. It can also package the result as a `.zip` archive.

It's meant for backing up sites you own, archiving your own content, and studying how static pages are built.

## Features

- Tkinter GUI with start URL, save folder, page limit, and delay settings
- Saves HTML pages, CSS, JavaScript, and images
- Rewrites links so saved pages work offline
- Handles `<picture>`, `srcset`, lazy-load attributes, `og:image`, preload images, and SVG references
- Follows CSS `url(...)` references, including fonts and background images
- Respects `robots.txt`
- Same-domain crawling only, with configurable page and asset limits
- Live log window and Stop button
- Optional `.zip` archive of the output folder

## Requirements

- Python 3.9 or newer
- Windows, macOS, or Linux

## Installation

```bash
pip install requests beautifulsoup4 lxml
```

Tkinter ships with most Python installers. On Linux you may need `sudo apt install python3-tk`.

## Usage

```bash
python site_ripper_gui.py
```

1. Enter the start URL, including `https://`.
2. Choose a save folder, or keep the default `ripped_site` folder next to the script.
3. Adjust the max pages and delay if needed.
4. Click **Start**. Progress appears in the log.
5. When the crawl finishes, open `ripped_site/<domain>/index.html` in a browser.

## Output

```
ripped_site/
└── example.com/
    ├── index.html
    ├── css/
    ├── js/
    └── images/
```

A `ripped_site.zip` file is created next to the folder if the option is enabled.

## Limitations

- **JavaScript-rendered content** is not captured. The crawler only sees the HTML the server sends. Single-page apps and games that build their UI in JavaScript will appear partly or entirely blank.
- **Backend services** such as Firebase, APIs, and databases are not copied. A saved page can't reach them.
- **Bot protection** (for example Cloudflare) may block the crawler with 403 or 404 responses.
- **Service workers and manifests** are tied to their original domain and won't work offline.

## Responsible use

Only use Site Ripper on sites you own or have permission to copy. Copying someone else's content can violate copyright and the site's terms of service. The crawler identifies itself with a User-Agent string, and you should set your own contact address in `HEADERS`.

## Configuration

Edit these values at the top of `site_ripper_gui.py`:

| Setting | Default | Purpose |
|---|---|---|
| `DELAY` | `1.0` | Seconds between requests |
| `MAX_PAGES` | `100` | Maximum HTML pages to crawl |
| `MAX_ASSETS` | `2000` | Maximum CSS, JS, and image files |
| `STRIP_FIREBASE` | `True` | Remove Firebase `<script>` tags from saved pages |
| `HEADERS` | `SiteRipper/1.0` | User-Agent string sent with requests |

## Project structure

```
site_ripper_gui.py   # crawler and GUI in one file
README.md
```

