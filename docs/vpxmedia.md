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

## Order

Where a game has files from several sources, the order under **Media > Sources** decides which
one fills a slot.  vpxmedia is one source among the others and has no special place.
