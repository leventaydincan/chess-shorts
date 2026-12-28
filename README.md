# chess-shorts

Videos for the YouTube channel @YourAIChessTeacher, and the tool that uploads them.

- The videos and thumbnails are in the `videos` branch.
- `queue/` holds what still has to go out, `done/` what is on YouTube.
- **Actions > Upload to YouTube** runs every hour and after every change in `queue/`.
- **Actions > Add a video > Run workflow** adds a video by hand. Upload the file to the `videos` branch first.
- At most 10 uploads in 24 hours.

It needs three repository secrets: `YT_CLIENT_ID`, `YT_CLIENT_SECRET` and `YT_REFRESH_TOKEN`. Never put these in a file.
