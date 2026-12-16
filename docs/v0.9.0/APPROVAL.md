# Spindle 0.9.0: Spotify approval packet

Status on **15 December 2026**: **not applied, not approved.** Nothing has been submitted,
registered, accepted or sent to Spotify or anyone else. Spindle 0.8.0 (Apple Music only) is the
current release and stays unchanged.

This file replaces [`docs/spotify-stage4/INQUIRY_DRAFT.md`](../spotify-stage4/INQUIRY_DRAFT.md) as
the working draft. The old draft is kept for the record and stays unsent.

It does three things:

1. It records what changed at Spotify in December, with the official links (section 1).
2. It lists the facts only the owner can give (section 3).
3. It gives one consolidated application text to adapt to the real form (section 4).

## 1. What changed in December

### Where these facts come from

The statements below come from the owner's worksheet dated **15 December 2026**. Claude did **not**
open the Spotify pages for this pass. Spotify's updated terms restrict how Spotify materials may be
used with AI tools, and the owner has not yet confirmed which AI-use controls apply (section 2).
The owner checks each line against the linked page and writes the date in the last column.

Earlier, on **7 December 2026**, the pages were read through a fetch tool that returns summaries
([stage 4 section 12](../spotify-stage4/README.md#12-policy-recheck-and-inquiry-draft)). Those
readings predate the 8 December announcement. Treat them as history, not as current rules.

| # | Statement (from the owner's worksheet) | Official source | Checked by owner on |
| --- | --- | --- | --- |
| 1 | On 8 December 2026 Spotify announced three tiers: Personal, Business and Partner | <https://developer.spotify.com/blog/2026-12-08-updates-to-spotify-for-developers> | |
| 2 | Business access no longer needs 250k monthly active users | same; <https://developer.spotify.com/business> | |
| 3 | A Business applicant must be a registered business, pass business verification (KYB), and have the app and its use case approved | <https://developer.spotify.com/business>; <https://developer.spotify.com/business/apply> | |
| 4 | Existing apps, including the owner's development-mode app, move to the Personal tier | <https://developer.spotify.com/business/documentation/web-api/concepts/access-tiers> | |
| 5 | Updated terms apply from **7 January 2027** for existing developers and from sign-up for new developers | <https://developer.spotify.com/terms> | |
| 6 | The updated terms cover AI-assisted development, data retention, privacy, an end-user licence (EULA) and branding | <https://developer.spotify.com/terms>; <https://developer.spotify.com/policy>; <https://developer.spotify.com/documentation/design> | |
| 7 | Restrictions on products integrated with other services, public broadcast and commercial streaming still apply. Business approval is not by itself an exception to a prohibited use | <https://developer.spotify.com/policy>; <https://developer.spotify.com/terms> | |

### What this changes in the old inquiry

- **Question 4 (quota) is mostly overtaken.** The old draft asked how a small tool could serve more
  than five streamers, given the 250k MAU floor. The new route is the Business tier: a registered
  business, verification and approval of the app and its use case.
- **The route changes.** The old draft pointed at the community forum, the Partner Application form
  and the legal-notice address. Use the Business application at
  <https://developer.spotify.com/business/apply> instead, if the owner qualifies. A separate signed
  agreement is still possible and may still be needed for the use itself.
- **Questions 1, 2, 3 and 5 still stand.** They ask whether the use is permitted at all
  (integration with Twitch, public broadcast, the commercial model), the display rules, and public
  distribution. Tier eligibility does not answer them.
- **The per-streamer Client ID idea is withdrawn.** Spindle will use one approved app. It will not
  use one Client ID per streamer to get around tiers or quotas.

## 2. Gate before any AI work on Spotify materials

The owner verifies, outside this tool, which contractual controls apply to AI-assisted development
under the updated terms: retention, training and disclosure. Until that is done:

- no Spotify documentation, sample code, API reference text or brand files are given to an AI tool;
- no Spotify metadata, artwork, audio, account data, raw responses, tokens, Client IDs, device IDs
  or listening history are given to an AI tool;
- AI work stays on independently written, provider-neutral code with locally invented test data;
- the owner reads the official documents and reviews any Spotify-specific code outside the AI tool.

The tests and the harness in `experiments/spotify_personal` already use locally invented values.
That stays the rule.

## 3. Facts only the owner can give

Enter these in Spotify's own form. Do **not** put them in this repository, in code, in logs, on
GitHub, or in an AI chat. Business verification documents in particular never go to an AI tool.

| # | Fact | Why Spotify needs it | Known now |
| --- | --- | --- | --- |
| O1 | Legal entity: registered name, jurisdiction, entity type, registration status | The Business tier needs a registered business | Vatari is a brand name in this repository. Nothing here shows a registered entity. **Do not present it as registered unless it is** |
| O2 | Verification documents and contact details the form asks for | KYB | Owner only |
| O3 | Distribution: public Windows download on GitHub; expected number of streamers; territories; who can get it | Use-case review | GitHub release is public. Numbers and territories: owner |
| O4 | Commercial model: free, donations, paid tiers, licence keys, sponsorship, ads, any planned "Pro" plan; whether the owner's streams are monetised | Commercial-use rules | Owner. Include anything planned |
| O5 | Automation: are requests queued automatically under the streamer's rules, or does the streamer approve each one? | Use-case review; manual approval may be a condition | Owner decision. Spindle 0.8.0 supports both: automatic requests can be turned off |
| O6 | Channel points: will a channel-points reward trigger Spotify requests? | Use-case review | Owner decision |
| O7 | Display: song shown only to the streamer in the app, or also in chat replies, an overlay or OBS? Artwork? | Display, attribution and broadcast rules | Owner decision. Spindle 0.8.0 replies in chat with the song name |
| O8 | Audio: the streamer's Spotify audio may be heard on their Twitch stream | Broadcast rules. **Do not say "no broadcast" if streams will carry the audio** | Owner. Music broadcast rights are a separate matter in any case |
| O9 | Contact name and details to share with Spotify | Form | Owner |

### If Vatari is not a registered business

Do not register a company or pay a fee only because approval might follow. The realistic options are:

1. **Ask first.** Use a documented Spotify route to ask whether this use could be approved at all
   (section 4, questions 1 to 3). Only then decide whether registering is worth it.
2. **Stay Apple Music only.** Keep 0.8.0 as the release and keep Spotify in the private harness.
3. **Register a business for reasons of its own** (tax, liability, other products). Then apply.
   That is a legal and financial decision for the owner, ideally with professional advice.

The Personal tier is for the developer's own use. It does not cover distributing a
Spotify-enabled Spindle to other streamers, and it does not make the Twitch use permitted.

## 4. Application text (adapt to the real form)

Remove every `[OWNER: …]` before sending. Do not soften the commercial or broadcast answers to make
approval more likely: an answer about a different use would not cover Spindle.

> **Spindle: song requests from Twitch chat, queued on the streamer's own Spotify Premium account**
>
> Spindle is a Windows desktop app from [OWNER: legal entity name, or your name if applying as an
> individual where allowed]. It helps Twitch streamers manage viewers' song requests. Today it works
> only with the Apple Music app on the streamer's PC
> (<https://github.com/vatariii/Spindle>). Spotify is not part of the released app. Our Spotify work
> so far is a separate personal test tool. It has tested sign-in, search, playback state and one
> manually confirmed queue addition on the developer's own account.
>
> We would like to know whether Spotify permits the following, and under what conditions:
>
> 1. The streamer signs in with their own Spotify Premium account (Authorization Code with PKCE,
>    loopback redirect, no client secret). Spindle asks only for the scopes it needs to read playback
>    state and the queue and to add to the queue. It stores the refresh token in Windows Credential
>    Manager on the streamer's PC.
> 2. A viewer requests a song in the streamer's Twitch chat [OWNER: and/or with a channel-points
>    reward]. Spindle looks the song up with the Web API.
> 3. [OWNER: choose one] The streamer approves each request before it is queued. / Requests that
>    pass the streamer's rules (duplicates, length, explicit content, per-viewer limits) are queued
>    automatically.
> 4. Spindle adds the track to the end of the streamer's own Spotify queue. It never starts, pauses,
>    skips, seeks, reorders or transfers playback. It treats Spotify's acceptance as "received", not
>    as proof of placement, and never resends an addition automatically.
> 5. While a request is waiting, Spindle reads playback state and the queue at a modest interval to
>    show the streamer whether it has arrived.
> 6. Spindle never hosts, records, caches or retransmits audio. Spotify plays on the streamer's own
>    device. [OWNER: say plainly whether the streamer's Twitch stream may carry that audio.]
> 7. Display: [OWNER: in-app only / also chat replies with title and artist / also an overlay or OBS
>    source; artwork yes or no].
> 8. Data: Spindle keeps the minimum needed to deliver a request and deletes Spotify data when the
>    streamer disconnects, within the period Spotify requires.
>
> Distribution: [OWNER: public download from GitHub; expected number of streamers; territories].
> Commercial model: [OWNER: exactly as it is or will be, including donations, paid tiers, sponsorship
> and whether streams are monetised].
>
> We know the Developer Policy restricts products integrated with streams or content from other
> services, synchronisation with visual media, and commercial streaming. Please tell us:
>
> 1. Is the use above permitted? If only part of it, which parts must change or be left out?
> 2. Does it need a separate signed agreement in addition to Business approval?
> 3. Which tier, scopes, user limits and quotas would apply?
> 4. What attribution, branding and link-back apply to title, artist and artwork, in the app and, if
>    allowed, in chat or on stream?
> 5. What retention and deletion periods apply, and what must the privacy notice and end-user terms
>    say?
> 6. Is any monetisation, or channel-points use, permitted with it?
>
> We will not enable or distribute Spotify support outside what you approve in writing. Music
> broadcasting rights are a separate matter, which we will not represent as covered by your approval.
>
> [OWNER: name and contact]

## 5. After Spotify answers

| Outcome | What happens |
| --- | --- |
| Approved for the use described | Keep the written approval, its date, its conditions and any signed agreement **privately**. Give Claude only a sanitized summary (section 6). Then the one implementation pass in [PLAN.md](PLAN.md) runs, limited to that scope |
| Approved in part | Build only what is approved. Rename the release and its claims to match (for example, not "Spotify Twitch integration" if Twitch use was refused) |
| Business tier granted, use not addressed | Not enough. A tier is not permission for a restricted use. Ask for clarification |
| Declined, or no answer | Spindle stays Apple Music only. No workarounds |

## 6. Sanitized scope record (what to tell Claude after approval)

Fill this in without names, IDs, document numbers or quotes from the agreement:

```text
Approval date:
Tier:
Use approved (one line each):
  Twitch chat requests to the streamer's own queue: yes / no / with conditions
  Automatic queueing under rules: yes / no (manual approval required)
  Channel points: yes / no
  Title and artist shown in app: yes / no;  in chat replies: yes / no;  on stream: yes / no
  Artwork shown: yes / no, and any conditions
  Public distribution of a Spotify-enabled build: yes / no
  Commercial use or monetisation: what is allowed
Scopes allowed:
User limit / quota:
Retention and deletion deadline:
Branding and attribution conditions:
Required end-user terms or privacy wording:
Separate agreement signed: yes / no
Anything explicitly forbidden:
```

## 7. What Claude will not do

- Submit, register, accept terms, or contact Spotify or anyone else for the owner.
- Build Spotify features in Spindle before approval, or hide them behind a switch.
- Use per-user Client IDs, private APIs, UI automation, unofficial protocols, proxies or scraping to
  get around a restriction.
- Connect Spotify to Twitch, OBS, channel points, overlays or audio routing without explicit written
  approval of that functionality.
- Treat a free app, a Premium account or an existing competitor as permission.
