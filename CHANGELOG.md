# Changelog

## 0.1.0 (not released yet)

The first public release.

- Syncs SRT and ASS subtitles to a reference subtitle, to audio, or to both:
  offsets, frame rates, cuts and ad breaks, stretches that drift, and files of
  several episodes. A file of other content is refused.
- A model (Claude Haiku 5.5 through OpenRouter by default) settles what the
  routine steps leave open; code does the timing math.
- Up to six reference subtitles per job, and the one that fits is chosen.
- The matched reference: the reference reduced to the lines the target has a
  counterpart for, for dual subtitles.
- Picture subtitles (PGS) read into text.
- Clean-up options for Japanese captions: the brackets around a thought or a
  voice off screen, round brackets left without a partner, speaker names with
  their readings or after such a bracket, sound descriptions in 〔〕 or over two
  lines with readings, and names and sounds whose brackets a caption put in
  lines of their own. A narrator's words in square brackets are told apart
  from sounds and stay.
- Broadcast captions that place every row by itself stay readable without
  their formatting and as SRT: readings go, and the rows of a caption become one
  line of text in the right order.
- An HTTP API with keys, rate limits, a daily budget and upload limits; HTTPS
  behind a proxy, or plain HTTP on a home network with `RETIMER_ALLOW_HTTP`.
- A server can keep a copy of the subtitles every job took in and put out, to
  look into a bad result later (`RETIMER_KEEP_SUBTITLES_DAYS`, off by default).
- A Dockerfile and a compose file for running it next to Jellyfin.
- The benchmark and the real-file kit used to measure it.
- Licensed under the AGPL-3.0.
