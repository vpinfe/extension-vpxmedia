# VPXMedia

VPXMedia is a media library for virtual pinball tables, kept at media.vpinplay.com.  This
extension is how VPinFE reads it.

## The key

VPXMedia needs a key for every request.  Sign in on VPXMedia, choose **API key** at the top, and
paste the key into Setup's Media step or into the extension's **Key** field.  The key is
checked when it is entered: a key VPXMedia does not accept is not kept, and the line under the
field says so.  A saved key VPXMedia later stops accepting is asked about once, and a row on
the Overview and on the extension's page asks for a new one.  **Clear** beside the field stops
using VPXMedia until another key is entered.

VPinFE never asks for your VPXMedia password.

## Which games it has media for

A game needs a VPS match, because VPXMedia files its media under the VPS id.  A game without
one shows nothing from VPXMedia.  A table VPXMedia lists under more than one VPS id is found by
any of them.

## Filling and newer files

VPXMedia fills the empty slots of games as they are added, when **Get Media for New Games** is
on, and **Download Missing Media…**, in the Media section of its panel under **System > Extensions**, fills the games already in the library.  It never
replaces a file on its own.  A file VPinFE placed from VPXMedia is offered as newer when
VPXMedia lists a different file in its place.

## Which kinds

Wheel, Logo, Audio, Audio on launch, Topper, Loading, Real DMD, Real DMD color, Flyer and
Instruction card.  A Topper, Loading or DMD file is a picture or a video; each is offered as
the kind it is.  VPXMedia's Other kind is not offered.

A slot's main file is listed first, and each alternate after it as **Alternate** and a number.
Each file is checked against the size and checksum VPXMedia gives before it is kept.

## What it sends

VPinFE asks VPXMedia for its whole library list once when it starts, and once a day after
that for only what changed.  The request carries your key and nothing about your tables: VPinFE
matches your games to the list on this device, by their VPS ids.  A game marked Private is never
looked up.  Files are downloaded from the same host with no key, one at a time.  When VPXMedia
asks VPinFE to wait, it waits, and keeps the list it has.

VPXMedia answers 60 list requests an hour for a key, which is far more than this uses.

## Choosing on VPXMedia

**Choose on VPXMedia**, in the extension's Media section, shows your games on VPXMedia so you can
choose their media there, on the website.  The first time, a window shows how many games and media
files it will send, and **Send** sends them.  Name the library under **Library Name**; it starts as this
device's name.  Choose what you want on the site and press Send to cabinet; a sync then
downloads the files you chose as one job, and **Undo** on **Last sync** puts the whole run back.

A file you chose to replace is copied into **Backups** first.  A file that has changed or been
filled since your games were sent is left as it is, and the job says so.  Nothing is replaced that
you did not choose and send.

Games added after you sent your games are not on the site.  A line **Add 2 New Games to VPXMedia** appears
under **Choose on VPXMedia** until they are.  Pressing it sends your games again with the new ones, so picks you have not sent to cabinet on the
site may be lost.  If you have already pressed **Send to cabinet** there, it says so and offers
**Sync Now**, which downloads your choices and then adds the games.  **Choose on VPXMedia** opens
the site as it is, once your games have been sent.

## Syncing

**Sync Now** asks VPXMedia once whether you have sent your choices.  If you have, they are
downloaded and your current games go back; if not, nothing changes and the site is left as it
is.  **Sync Automatically** does the same hourly, daily, weekly or monthly (every 28 days),
and a library has to have sent its games before a schedule can be chosen: picking one first
asks to send your games, and Cancel puts the choice back.  A sync that finds
nothing is not listed under Jobs; one that downloads files, or fails, is listed as **Sync with
VPXMedia**.  A key VPXMedia turns away stops the schedule until the key is replaced.

### What it sends

The library's name, each table's folder and file names and VPS ids, each media file's name, size
and fingerprint, and this extension's name and version.  Never the files themselves.  A game
marked Private is never sent.  A library of more than 5,000 tables, or a
list over 5 MB, sends nothing and says so; a table with more than 200 media files, or a folder
name VPXMedia cannot take, is left out and named in the job.

## Order

Where a game has files from several sources, the order under **Settings > Library > Media** decides which
one fills a slot.  VPXMedia is one source among the others and has no special place.
