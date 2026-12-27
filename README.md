# watch-video

A skill for Claude Code that lets Claude watch and listen to a video. Give it a file or a link and it produces sheets of time-stamped pictures for Claude to look at, plus one timeline of what is said and by which speaker, what text appears on the screen, and which sounds and music are heard. It can also find the moment something is said or shown.

Speech, text, speaker and sound recognition all run on your own computer, with no API keys. The internet is used only to download the video you ask for, and the tools and models on first use. The pictures and the report are then read by Claude like any other file.

## Example

From the 60-second test video in this repo:

```
0:12.5  SAID (speaker 1): First, the rules. Never risk more than $250.
0:12.7  SHOWN: Risk checklist
0:14.9  SHOWN: Max loss 250 dollars
0:17.1  SHOWN: Two trades per day
0:18.3  SAID (speaker 2): And how many trades can I take each day?
0:24.7  SHOWN: System diagram / serial no. ZX-90817
0:29.1  SHOWN: INPUT A7 | FILTER | OUTPUT B3 / FLASH CODE 5521
0:30.0-0:34.0  HEARD: Beep, bleep (81%)
```

## Install

You need Python 3.12 or newer and [ffmpeg](https://ffmpeg.org) on your PATH. YouTube links also need [Node.js](https://nodejs.org) or Deno.

```bash
git clone https://github.com/advrbk/watch-video ~/.claude/skills/watch-video
```

Start a new Claude Code session and share a video. The first run builds its own Python environment in `~/.cache/watch-video` and downloads the models, which takes a few minutes. Your other Python packages are not touched.

## Use

Ask Claude in plain words:

- "Summarise this: https://youtu.be/..."
- "When do they mention the refund policy in meeting.mp4?"
- "What does the small text at 1:12 say?"

Or run it yourself:

```bash
python scripts/watch.py talk.mp4                                # full report
python scripts/watch.py talk.mp4 --quick                        # the gist
python scripts/watch.py find talk.mp4 "refund policy"           # when is it said, shown or heard?
python scripts/watch.py search "refund policy"                  # across every video watched before
python scripts/watch.py talk.mp4 --at 1:12 --crop 0.5,0,0.5,0.5 # zoom into the top right quarter
python scripts/watch.py doctor                                  # check the setup
```

[SKILL.md](SKILL.md) lists the other options.

## How it works

| Part | Method |
|---|---|
| Pictures | Scans the video at low resolution, then picks frames that differ most from each other. Blank and mid-transition frames are avoided and finished slides preferred. |
| On-screen text | [RapidOCR](https://github.com/RapidAI/RapidOCR). Each line is reported once, at the time it appeared. |
| Speech | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) with word timings, or the site's own captions for long videos. |
| Speakers, sounds | [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) speaker separation and audio tagging. |
| Music | Tempo and key estimated from the signal. |
| Downloads | [yt-dlp](https://github.com/yt-dlp/yt-dlp). |

Results are stored per video, so a second question about the same one takes seconds.

## Measured results

`tests/make_test_video.py` builds a 60-second video with known answers (Windows only, because it uses the built-in voices). On it:

- 18 of 18 on-screen lines read, including tiny print and a code shown for 0.6 s
- sentence start times within 0.3 s
- 2 of 2 speakers, the beep, 120 BPM and C major all correct
- two speech mistakes: "our revenue" became "are revenue", and one word was invented in a pause (it was marked `[unsure]`)

That is one clean, synthetic video, so expect less on noisy ones. The speaker count was also right on the four sample recordings from sherpa-onnx (4, 2, 2 and 2 people).

On a 2015 four-core laptop processor without a graphics card, an 8.5-minute YouTube video took 131 s in full and 20 s with `--quick`, download not included.

## Limits

- Pictures are samples, so a very quick action can be missed.
- Names and numbers can be misheard. Speaker numbers are guesses, and people talking at once get mixed up.
- It does not identify songs, tone of voice or people.
- Tested on Windows 11 with Python 3.13, local files, YouTube, TikTok, Instagram and direct links. macOS, Linux and X should work but are untested, as are videos over 10 minutes.
- TikTok and Instagram refuse some posts to visitors who are not signed in, and Instagram sometimes hands over a video without its sound. The report says so when that happens. If you have the file, use that instead.
- It does not get around private, members-only or DRM-protected videos. Download only what you are allowed to.

## License

MIT, see [LICENSE](LICENSE). The tools and models it downloads have their own licences.
