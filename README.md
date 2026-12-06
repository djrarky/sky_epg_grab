# Sky EPG Grabber

This Docker container fetches Sky TV EPG data for a specified UK region and serves it as an XMLTV file via HTTP.

## Features

- Includes numbered UHD channels missing from Sky's standard guide, using Sky's official Sky Q schedule API
- Fetches up to 7 days of EPG data
- Includes Program titles, descriptions and images
- Auto-refreshes on a defined schedule
- Serves `sky.xml` over HTTP (`http://localhost:8855/sky.xml`)
- Configurable region, EPG length, refresh rate, and channel logo size

## Docker Run

```bash
docker run -d \
  --name sky_epg_grab \
  -p 8855:8855 \
  -e REGION=7 \
  -e EPG_DAYS=7 \
  -e REFRESH_HOURS=48 \
  --restart unless-stopped \
  ghcr.io/djrarky/sky_epg_grab:latest
```
## Docker Compose
```yaml
services:
  sky_epg_grab:
    image: ghcr.io/djrarky/sky_epg_grab:latest
    container_name: sky_epg_grab
    ports:
      - "8855:8855"
    environment:
      REGION: 7          # 1 for London (default), 2 for Essex, 3 for Central Midlands...
      EPG_DAYS: 7        # Number of days of guide data to grab (1–7 days) - 7 days is default
      REFRESH_HOURS: 48   # How often to refresh the EPG - 6 hours is the default.
    restart: unless-stopped
```
## Shutdown

The entrypoint handles `SIGTERM` and `SIGINT` by stopping the HTTP server and any
active EPG refresh or refresh timer, waiting for its child processes to exit, and
then exiting. This also works while waiting between refreshes. The default
`SIGTERM` stop signal can be used without a Compose override.

After updating the entrypoint, rebuild the image (or pull a published image
containing the change) and recreate the container to apply it.

## Environment Variables
|    Variable   | Default | Description |
|:-------------:|:-------:|:------------|
| REGION        | 1       | Sky TV region ID. Visit [sky.com/tv-guide](https://www.sky.com/tv-guide), choose your region, and check the URL for `4101-x` — `x` is your region number. Example: `1` = London HD, `2` = Essex HD |
| EPG_DAYS      | 7       | Number of days of EPG to fetch (1–7) |
| REFRESH_HOURS | 6       | How often to update the XML (in hours) |
| LOGO_SIZE     | 512     | Maximum channel logo width and height in pixels; overridden by `--logo-size` |

## Channel logo size

Channel logos default to a **512 × 512 bounding box**. Sky preserves each logo's
aspect ratio and serves the resized image directly. The grabber puts that URL in
the XMLTV file; it does not download or resize the logo itself. Programme artwork
keeps its existing 1200-pixel, 16:9 setting.

Choose a size with `--logo-size` when running the script:

```bash
python3 sky_epg_grab.py sky.xml --logo-size 1024
```

Or pass the argument after the Docker image name:

```bash
docker run -d \
  --name sky_epg_grab \
  -p 8855:8855 \
  -e REGION=7 \
  --restart unless-stopped \
  ghcr.io/djrarky/sky_epg_grab:latest --logo-size 1024
```

For Docker Compose, add `command: ["--logo-size", "1024"]` to the service.
Alternatively, set `LOGO_SIZE=1024` in the environment. The command-line argument
takes precedence over `LOGO_SIZE`; if neither is set, the default is 512.
The chosen size is used on every scheduled refresh.

Accepted values are integers from **1 to 10000**, or **0** for the original image.
Sky does not enlarge images beyond their original resolution. Original and large
images can exceed m3u-editor's image limit; 512 is the recommended setting for
channel logos.

## Credit
Based on [Plebster/sky_epg_grab](https://github.com/Plebster/sky_epg_grab) & [GitHub: jtee3d/sky_epg_grab](https://github.com/jtee3d/sky_epg_grab)

## Numbered UHD channels

The grabber preserves the standard Sky region lineup and supplements missing
numbered channels from Sky's official Sky Q (Atlantis) service list. For example,
region 7 includes TNT Sports Ultimate at `493.uk` through this source. Each added
channel uses its own Sky Q programme schedule; existing channel IDs, numbers and
regional services retain their standard guide source. Unnumbered event services
and services without schedule support are excluded.

Both APIs must respond successfully before a refresh is published. The complete
XML is replaced atomically, so a failed fetch keeps the last successful guide.
No IPTV provider credentials or playback connections are used for EPG refreshes.
