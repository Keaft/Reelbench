# Reelbench

**The last mile between your rips and your library.**

*Cut, clean up, and name ripped movies and TV shows for Jellyfin, Plex, or Emby.*

Reelbench picks up where Automatic Ripping Machine (ARM) leaves off: joining multi-disc movies, frame-accurate cuts with subtitles and chapters kept aligned, track cleanup, crop and transcode with your HandBrake presets, and TV episode identification and naming.

## Scrubbing and playing


Hover over the timeline for a small picture of that moment; the same bubble follows you while dragging.
In the TV tab, an **Opening** strip under the viewer shows the first minutes of the selected title (episode title
cards, opening narration); click a picture to jump there. Previews are throttled and only the newest request is
loaded, so scrubbing through big Blu-ray remuxes stays responsive.

Playback **skips over cut sections** by default; untick **Skip cuts** next to the play button to watch them as normal. Scrubbing or stepping into a cut always works.
The timeline under the preview is also the play bar:

- **Space** plays from the playhead and pauses again; the playhead moves as the movie plays, and the next stretch is prepared in the background so playback keeps going (across discs too).
- **← / →** step one frame (pausing first if playing), **Shift+← / →** jump 1 s, **↑ / ↓** jump 10 s (playing continues), **M** mutes.
- **I** / **O** mark where a cut starts and where the movie resumes; marking pauses, so you can step to the exact frame and press again.
- **Click or drag** on the timeline to move the playhead. While dragging, **move the pointer upward** for finer control, like YouTube: each step up divides the speed (1, ½, ¼, 1/10, 1/25, 1/100) and a label shows the seconds per pixel.

Playback is a 480p preview made on the fly (cached), so sound and picture are for checking timing, not quality.

## Squished picture? Fix the shape

DVD rips are stored at 720x480 or 720x576 and rely on a flag saying whether to show them as 4:3 or 16:9.
When that flag is missing or wrong, people look too thin or too wide. In the Movie tab, **Picture shape**
sets the shape of the *final* picture (after any crop): pick 4:3, 16:9, 1.85:1, 2.35:1 and so on, or type
your own. The preview above the timeline shows the frame at that shape, so you can judge it by eye
before encoding anything.

- **Lossless mode:** only the display flag changes. Nothing is re-encoded.
- **Re-encode mode:** also flag-only by default, so no pixels are stretched or blurred. Tick
  **Resize to square pixels** for players that ignore the flag.
- Command line: `--aspect 16:9` on `joincut` or `render` (and `--square-pixels` on `render`).

## ffmpeg with H.265

If your system ffmpeg is missing or lacks the `libx265` encoder, Reelbench downloads a full static build into its own
folder (`~/.config/reelbench/bin`, nothing system-wide) in the background at startup, and uses it from then on.
Linux (x86-64/arm64) and Windows are supported. `python3 reelbench.py get-ffmpeg` does it by hand;
set `REELBENCH_NO_DOWNLOAD=1` to prevent it, or `REELBENCH_FFMPEG` to use your own build.

## Inbox: watch a folder

Choose a folder to **watch** once; Reelbench remembers it, rescans when you open the tab (and every
20 seconds while it is open, picking up only real changes) and shows two simple lists, **Movies** and **Shows**.

- Click a title to open it: edit the name, **Look up…**, then **Open in Movie editor** (or **Open in TV**).
- Each title lists its disc/episode files. Click the arrow beside a file for its length, size, picture, audio, subtitles and chapters.
- Extras and earlier edits are tucked behind a link; a filter box narrows long lists.
- When a title spans several rips (ARM's repeat folders), they are listed in the order ARM started them. If a disc was re-ripped out of order, type the real **Disc #** beside that rip; it is remembered.
- Several folders for one title (a second attempt, ARM's `_<timestamp>` copies, loose `Disc 1`/`Disc 2` files) become one entry.

If something isn't in a `Movies`/`Shows` folder, a **Sort them…** wizard asks whether each title is a movie or a show
(nothing moves yet), then offers a preview to tidy them into `Movies/` and `Shows/` inside the watched folder.
It never overwrites or deletes, loose files get a folder of their own, and an **Undo** button appears right after.
You can also just keep your folders as they are; your choices are remembered.

The watched folder must be inside one of the folders allowed in Settings. `python3 reelbench.py scan "/path"` prints the same grouping.

## Naming: lookup is optional, typing always works

Folders from ARM are sometimes badly named, so every place that needs a name lets you **type it**,
and offers a lookup to help. Lookup sources, set up in **Settings → Name lookup**:

| Source | Needs | Notes |
|---|---|---|
| **Your media server** (Jellyfin or Emby) | server address + an API key from its dashboard | Recommended. Uses your server's own "Identify" search, so no extra account. Plex has no such API. |
| **TMDB** | your own free key | See the terms notes below. |
| **OMDb** | your own free key | Same idea as ARM's OMDb setup. |

*Automatic* mode uses the first one you've set up. With none set up you can still type names:
the Movie tab's **Look up name…** has a **Use what I typed** button, the Inbox cards have an
editable name, and for TV shows **Not listed? Type it myself…** lets you give the show name and
episodes per season (files then become `Show S01E02.mkv`). TV shows otherwise use TVmaze, which needs no key.

Keys stay on your computer (the settings database is owner-only), are never sent back to the
browser, and are never part of this repository.

### TMDB terms (when you use your own key)

Choose the non-commercial option when you request the key. Reelbench is free and open source, which
is what that licence covers; please don't add ads, paid tiers or donation links around TMDB data
without a written agreement from TMDB. Cached TMDB data expires after 30 days (Settings has
**Clear TMDB cache**). Requests identify themselves as `Reelbench/<version>`.

*This application uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.*
Place TMDB's official logo (from their brand assets page) at `reelbench/web/static/tmdb-logo.svg`
and it will show in the footer.

## Start it

```
./run.sh                 # Linux, macOS, NixOS: starts the web app and opens your browser
./run.sh --port 9000     # options go to "serve"; other commands work too: ./run.sh scan <folder>
run.bat                  # Windows
```

`run.sh` checks for Python 3.10+, ffmpeg and mkvmerge. If something is missing and Nix is installed
(NixOS included) it fetches them into a temporary shell, so nothing is installed globally; otherwise it
tells you what to install. Reelbench itself has no Python dependencies.

## Quick start: the web app

```
python3 reelbench.py serve
```

This opens http://127.0.0.1:8765 in your browser. On the first visit, go to
**Settings** and set:

* **Folders I may open:** where ARM drops rips, e.g. `/home/jacob/Desktop/Media Processing`.
* **TV library folder** and **Movie library folder:** where finished files go.

The server only listens on this computer. Use `--host 0.0.0.0` to open it
from another machine on your network.

Requirements: Python 3.10+, ffmpeg/ffprobe, MKVToolNix. No pip packages.
Episode names come from TVmaze (free, no API key).

### TV Episodes tab

1. **Ripped titles.** Add the folder ARM made for a disc. Each title shows a
   thumbnail, its length and its size.
2. **Show.** Search, then pick the show. Every episode is listed with its
   still image, air date and summary.
3. **Match.** "Suggest pairing" pairs titles in disc order, starting at the
   first episode not already written from an earlier disc. It also spots:
   * **"Play All" titles** (several episodes long): skipped
   * **Double-length titles:** two episodes, named `S01E03-E04`
   * **Short extras:** skipped

   To check a match, click a title and scrub through it. Use the arrow keys to
   step one frame or one second, or **Space** to hear 8 seconds. The paired
   episode's still and summary are shown beside it for comparison. To fix a
   pair, select the title and click the right episode. **Shift+click** adds a
   second episode. If everything from one title on is off by one, use **All
   one episode earlier/later**.
4. **Tracks.** These start from your MKVToolNix rules (below). Change anything,
   then use **Use these track choices for the N other titles with the same tracks**.
5. **Preview names, then Write episodes.** Files are written as
   `Show (Year)/Season 01/Show S01E05 - Title.mkv`. This is a lossless remux:
   tracks are kept, renamed and flagged as planned, chapters are kept, and tags
   are removed. Your originals are left alone, or moved to `_processed` if you
   choose that in Settings.

   **History → Undo** deletes the written episodes, puts moved originals back,
   and frees those episodes for pairing again. Batches are saved automatically,
   so you can close the page and come back.

### Movie tab

1. Add the disc file(s) in order.
2. **Cut.** Scrub the joined timeline (chapters and disc joins are marked). Press
   **I** ("Cut from here") on the first frame to remove, then **O** ("Resume
   here") on the first frame to keep. Cuts are listed with times you can type.
3. **Output.** Choose **Re-encode** (frame-exact cuts with your HandBrake
   preset; crop black bars automatically or as the preset says) or **Lossless**
   (cuts snap to keyframes).
4. **Tracks.** Edit the source tracks and, when re-encoding, the encoded audio
   tracks: names, default flag, order, keep or drop.
5. **Check plan** shows the output path, the new length, and every chapter's
   old and new time. **Start** runs it on the **Jobs** tab with progress and
   cancel.

### Your track rules (the defaults, all editable)

Taken from your MKVToolNix screenshots:

* **Audio:** English, no commentary. One surround track (AC-3 5.1) named
  **"Surround 5.1"** and set as the **default**, plus one stereo track (AAC)
  named **"Stereo"**. Extra pairs from a second source track are unchecked.
  For a stereo-only source, the 2-channel AC-3 copy is dropped and AAC
  "Stereo" becomes the default.
* **Subtitles:** English only, in the best available format: **PGS**, then
  **SRT**, then **VobSub**. Never default; the forced flag is kept.
* **Chapters** are kept. **Global and track tags** are removed.
* **When re-encoding:** the main English track becomes AC-3 5.1 "Surround 5.1"
  (default) plus AAC "Stereo", or just "Stereo" for a stereo source.

---

## Command line

The same engine also runs without the browser:

| Command | What it does | Re-encodes? | Cut accuracy |
|---|---|---|---|
| `render` | join + cut + crop + encode with your HandBrake preset, subtitles and chapters re-timed | yes | exact frame |
| `joincut` | join + cut + strip tracks, subtitles and chapters re-timed | no | nearest keyframe |
| `probe` | list tracks (with IDs) and chapters | — | — |

## Render (frame-accurate cut + encode)

This replaces the Avidemux → re-rip → HandBrake routine. It decodes the
original rips, so a cut can land on any frame, not just keyframes, then
encodes once with your HandBrake settings.

```
python3 reelbench.py render "Disc 1/title_t00.mkv" "Disc 2/title_t00.mkv" \
    -o "Movie (1999)/Movie (1999).mkv" \
    --preset presets/SD_NoCrop_Slow.json \
    --remove d1@1:48:10.2-1:52:31.4 --remove d2@0-1:05.3
```

* `--avidemux cuts.py` and `--job file.json` work here too, so you can still
  pick cuts visually in Avidemux. Save the **project**; you don't need to save
  the video.
* `--preset` reads a HandBrake preset export directly: encoder, speed, RF,
  CFR/VFR, deinterlace (decomb), crop mode, the audio encoder list, and the
  audio/subtitle language lists. Your three presets are in `presets/`.
  Without `--preset`, it uses the same settings as your presets:
  x265 slow RF20, AC3 448k 5.1 + AAC 192k stereo per audio track, English only.
* `--crop auto` (or the Fake Widescreen preset) finds black bars by sampling
  10 points in the movie. `--crop none` turns it off, and
  `--crop 64:68:0:2` (top:bottom:left:right) sets exact values.
* `--speed ultrafast` does a quick test encode before you commit to `slow`.
  `--rf` overrides the quality.

What happens:

1. Each cut is moved to the start of the nearest real frame, and the plan is shown.
2. Subtitles are extracted from every disc, moved to their new times, and
   merged into one track per language:
   * **Text (SRT/ASS):** a line that crosses a cut is trimmed at the cut.
   * **Blu-ray (PGS):** a subtitle still on screen at a cut is cleared there. One
     that started in a removed part and is still showing is re-shown where the movie resumes.
   * **DVD (VobSub):** subtitles that start in a removed part are dropped. One shown
     right before a cut may stay up a moment longer, because its on-screen time is
     stored inside the subtitle picture.
3. ffmpeg trims the pieces from each disc, joins them, deinterlaces, crops,
   and encodes the video and audio.
4. mkvmerge combines the video, audio, subtitles and chapters into the final MKV.

Tested on generated discs: every frame at every cut matched the intended
source frame, and every subtitle landed within 1 ms of its calculated time.

---

## Join & Cut (lossless)

Joins multi-disc rips into one file and cuts parts out. Subtitles and
chapters stay lined up with the picture, and nothing is re-encoded.

### Why this works where Avidemux doesn't

Avidemux only carries video and audio through its cuts. Here, **mkvmerge**
does the appending and the cutting in one pass, so every track (video, all
audio, PGS/VobSub/SRT subtitles) is cut at the same spot.

mkvmerge won't adjust chapters through cuts. So Reelbench:

1. reads each disc's chapters and shifts disc 2's chapters by the length of disc 1,
2. shifts every chapter earlier by the amount removed before it,
3. moves a chapter that was inside a removed part (for example disc 2's
   "previously on" recap) to the cut point where the movie resumes,
4. merges chapters that end up less than a second apart, then renumbers
   generic "Chapter NN" titles. Real chapter names are kept.
5. writes the result into the file with `mkvpropedit`.

mkvmerge can only cut on video keyframes. So that the chapters match exactly,
Reelbench first looks up the real keyframe after each cut point and
does all of its math on those positions. It reads only a few seconds of the
file around each cut, so this is fast even for Blu-ray rips.

### Option A: keep using Avidemux to choose the cuts

1. In Avidemux, open disc 1. Then **File > Append** disc 2.
2. Make your cuts as usual, with Video Output set to **Copy**.
3. **File > Project Script > Save As Project**, e.g. `cuts.py`. You don't
   need to save the video from Avidemux.
4. Run:

```
python3 reelbench.py joincut --avidemux cuts.py -o "Movie (1999).mkv"
```

If the files have moved since you saved the project, list them in order
before `--avidemux`:
`joincut disc1.mkv disc2.mkv --avidemux cuts.py -o ...`

### Option B: type the cuts

```
python3 reelbench.py joincut disc1.mkv disc2.mkv -o "Movie (1999).mkv" \
    --remove 1:48:10-1:52:31 \
    --remove d2@0:00-1:05
```

* Plain ranges use the **joined** clock, the one you see in Avidemux after appending.
* `d2@...` ranges use **disc 2's own** clock. This is handy when you read
  times off each disc separately.
* Times can be `SS`, `MM:SS`, or `H:MM:SS.mmm`.
* `--keep` works too, if you'd rather list what to keep.

### Option C: job file

Save the setup as JSON and rerun or tweak it later. See `examples/`.

```
python3 reelbench.py joincut --job examples/job.manual.json
```

### Track cleanup (your MKVToolNix step) in the same pass

```
--lang eng            keep only English audio and subtitles
--drop-commentary     drop audio tracks named "...Comment..."
--drop-track 3        drop track ID 3 from every disc (IDs come from 'probe')
```

DVD commentary tracks are often unlabeled. Run `probe` first and use
`--drop-track` for those. This also works on a single file with no cuts:
`joincut movie.mkv -o clean.mkv --lang eng --drop-track 2`.

### Safety

* It always prints the full plan first (cuts, keyframe adjustments, tracks,
  chapter old→new) and asks before writing. Use `-n` for a plan-only dry run.
* Your source files are never changed. The output is built in a hidden
  `.reelbench-work-*` folder, then moved into place.
* It won't overwrite an existing output unless you pass `--overwrite`.
* Afterwards it checks the output's length and chapter count against the plan.
* If the discs' kept tracks don't match (for example, disc 2 has an extra
  audio track), it stops and shows both lists instead of building a bad file.

### Notes

* Reordering scenes isn't supported. Join & Cut only removes parts.
* Avidemux's internal clock can sit a fraction of a second off the MKV
  timestamps on some sources. If the cut points look off by a frame or two,
  use the plan's keyframe list to check.

---

## Roadmap

| Module | Replaces | Idea |
|---|---|---|
| ✅ Render | Avidemux + re-rip + HandBrake | done: frame-accurate cuts, preset-based encode |
| ✅ Join & Cut | Avidemux saving + manual sub/chapter fixing | done (lossless, keyframe cuts) |
| ✅ Track cleanup | MKVToolNix GUI | done (part of both) |
| ✅ Fake-widescreen fix | manual HandBrake crop | done: `--crop auto` |
| ✅ Cut picker | Avidemux | done: web UI scrubber, I/O keys |
| ✅ TV episode matching | manual identify + rename | done: TVmaze suggestions, edit, undo |
| Movie lookup | typing title/year | TMDB search for the movie name and year |
| Cleanup & rename | `movie_cleanup.py` | fold in as `reelbench cleanup` |
| Library report | `jellyfin_library_exporter.py` | fold in as `reelbench report`, flag "Fake Wide" titles as fix candidates |
| Pipeline tracker | — | SQLite list of every movie and its stage (Ripped → Trimmed → Transcoded → Named → In Jellyfin) |
| Web UI | — | local browser UI over the same modules: pick cuts, watch progress, approve steps |

Run tests with: `python3 -m unittest discover -s tests -t .`

## Jobs

The Jobs tab updates in place (an open log stays put and follows the end unless you scroll up). Each job shows
percentage, time taken and an estimate of time left, and the log is time-stamped with the plan, encode speed and size
every 30 seconds, and the final size and length check.

## Movie editor: sections, listening, and the re-rip notice

- The Movie tab keeps the basics in view (source, preview and cuts, what should happen to the video) and puts the rest in sections you open when you need them: **Picture: shape and black bars** and **Tracks**. Each section's header summarises what is set. Picture opens by itself when black bars are found.
- **Listen while you preview.** In the track list, click 🔈 hear on an audio track to add it to the preview, and again to drop it. Several can play together. Tracks you don't want, untick under Keep. The same works in the TV tab.
- **Re-rip notice.** If a file was already encoded once and has black bars built in (a 4:3 picture inside a 16:9 frame, fake widescreen), taking them off means a second lossy encode. Reelbench says so and suggests re-ripping the disc untouched. You can still re-encode anyway, or keep the bars and just clean up tracks and chapters.
