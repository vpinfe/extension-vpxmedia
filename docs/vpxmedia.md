# vpxmedia

vpxmedia is a media library for virtual pinball tables, kept at media.vpinplay.com.  This
extension is how VPinFE reads it.

## The key

vpxmedia needs a key for every request.  Sign in on vpxmedia, choose **API key** at the top, and
paste the key into Setup's Media step or into the extension's **Key** field.  The key is
checked when it is entered: a key vpxmedia does not accept is not kept, and the line under the
field says so.  **Test** asks vpxmedia again whether it accepts the key now, and **Remove the
Key** stops using vpxmedia until another is entered.

VPinFE never asks for your vpxmedia password.

## Which games it has media for

A game needs a VPS match, because vpxmedia files its media under the VPS id.  A game without
one shows nothing from vpxmedia.

## Which kinds

Wheel, Logo, Audio, Audio on launch, Topper, Loading, Real DMD, Real DMD color, Flyer and
Instruction card.  A Topper, Loading or DMD file is a picture or a video; each is offered as
the kind it is.  vpxmedia's Other kind is not offered.

A slot's main file is listed first, and each alternate after it as **Alternate** and a number.
Each file is checked against the size and checksum vpxmedia gives before it is kept.

## What it sends

Searches are made when you open the Online tab of Add or Replace.  They go to `media.vpinplay.com` with your key, for the one game you are choosing media
for.  A game marked Private is never asked about.  Files are downloaded from the same host with
no key.  vpxmedia answers 300 searches an hour for a key, and VPinFE stops asking automatically
at two thirds of that, and waits when vpxmedia says to.

## Reviewing a library on vpxmedia

**Review on vpxmedia**, on the extension's page, lists your library on vpxmedia so you can choose
its media there, on the website.  Name the library under **This library's name on vpxmedia**;
it starts as this device's name.  Press the button and a job waits with an **Open** button that
goes to the review.  Choose what you want there and press Send to cabinet; VPinFE then saves
the files you chose as one job, and **Undo** on that job puts the whole run back.

A file you chose to replace is copied into **Backups** first.  A file that has changed or been
filled since the list was made is left as it is, and the job says so.  Nothing is replaced that
you did not choose and send.

The review waits up to a day, does not hold up other jobs, and is picked up again after a
restart.  Stopping the job forgets it.

### What a review sends

Each table's folder and file names and a fingerprint of each media file, never the files
themselves.  A game marked Private is never sent.  A library of more than 5,000 tables, or a
list over 5 MB, sends nothing and says so; a table with more than 200 media files, or a folder
name vpxmedia cannot take, is left out and named in the job.

## Order

Where a game has files from several sources, the order under **Media > Sources** decides which
one fills a slot.  vpxmedia is one source among the others and has no special place.
