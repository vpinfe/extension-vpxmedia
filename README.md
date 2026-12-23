# VPXMedia

An official extension for [VPinFE](https://github.com/vpinfe/vpinfe).  It gives VPinFE the wheels, logos, flyers, sounds and more from [VPXMedia](https://media.vpinplay.com), as an Online source for any game that is matched to the Virtual Pinball Spreadsheet.

It comes with VPinFE and stays off until you enter your key.  It sends VPXMedia only which game you choose media for, never a private one.  Your games are the one exception, and they go only after you press **Choose on VPXMedia** or turn on **Sync Automatically** and confirm: they carry your library's name, your tables' folder and file names and VPS ids, each media file's name, size and fingerprint, and this extension's name and version.  It sends no files and never a private game.

## What it does

- **Offers files to pick from.**  The Online tab of Add and Replace lists what VPXMedia has for a slot, the main file first and its alternates after it.
- **Lets you choose on the website.**  **Choose on VPXMedia** shows your games on the site, where you choose the media.  Press Send to cabinet there, and a sync downloads what you chose as one job with one Undo.  If you added games since you last sent them, a line such as **Add 2 New Games to VPXMedia** sends them.
- **Syncs on a schedule.**  **Sync Automatically** checks for your choices hourly, daily, weekly or monthly, and **Sync Now** checks once.

To use it, sign in on VPXMedia, choose **API key** at the top, and paste the key into **Setup** or into the extension's page under **System > Extensions**.  To stop using it, remove the key there, or switch it off under **Settings > Library > Media**.

See [docs/vpxmedia.md](docs/vpxmedia.md) for the details.
