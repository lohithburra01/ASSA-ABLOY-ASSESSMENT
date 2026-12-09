# HUD layout and drawing style

The video is 1080 x 1920. Every position below is a constant at the top of `raceline_video.py` (lines 76-139) and every
font is loaded in `render_video` (lines 909-914). HUD code uses these names, not pixel numbers.

## The HUD, top to bottom
| What | Constant | Font | Colour |
|---|---|---|---|
| Title "THE OPTIMAL LAP" | `TITLE_Y_1` = 320 | `font_title` | white |
| Track name | `TITLE_Y_2` = 400 | `font_sub` | grey |
| Mini-map (top right) | `MAP_Y_TOP` = 460, `MAP_SIZE`, `MAP_X_RIGHT_INSET` | - | - |
| Power-mode label | `MODE_LABEL_Y` = 1050 | `font_mode_label` | `MODE_COLORS` |
| Speed value | `SPEED_Y` = 1112 | `font_speed` | (255, 255, 255) |
| "KM/H" label | `SPEED_Y + KMH_Y_OFFSET` | `font_speed_unit` | (200, 200, 200) |
| Lap time | `LAP_Y` = 1240 | `font_sub` | grey |
| Watermark | `WATERMARK_Y` = 1288 | `font_wm` | grey |
| 3D elevation view | `EL3D_Y0` = 1310 to the bottom | - | - |

## The speed row
- Columns: left `WIDTH // 4`, centre `WIDTH // 2` (the speed), right `3 * WIDTH // 4`.
- A number in this row is drawn like the speed: the value at `SPEED_Y` in `font_speed`, (255, 255, 255), and a
  one-word capital label under it at `SPEED_Y + KMH_Y_OFFSET` in `font_speed_unit`, (200, 200, 200).

## Drawing style
1. Text is drawn with `draw_centered(...)` in the frame loop's text-overlay block, next to the speed.
2. Labels are one plain word in capitals, like "KM/H". No legends, no explanations, no sentences.
3. Only the fonts and colours in the table above.
4. Every element keeps its constant: a change to the HUD does not move anything already on it.
