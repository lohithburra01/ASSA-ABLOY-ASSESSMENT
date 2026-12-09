Put the renderer's two font files here before building `Dockerfile.s3`: `Formula1-Bold_web_0.ttf.ttf` and
`Formula1-Regular_web_0.ttf.ttf`. They are F1's fonts, so they are kept out of git (`.gitignore`) and only
go into the private image. Without them the Linux image falls back to Pillow's small default font.
