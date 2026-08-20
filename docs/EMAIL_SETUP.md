# Sending email from ZamPredict

ZamPredict sends three kinds of message: the password-reset link, the
address-confirmation link, and the alert digest. All three go through one SMTP
account that you configure once in `.env`.

This guide uses Gmail, because almost everyone already has an account and it is
free. Any other SMTP provider works the same way — only the server name and port
change.

**You do not have to set this up to use ZamPredict.** With no mail settings at
all, the app writes every message to `var/logs/zampredict.log`, and while
`APP_ENV=development` the forgot-password page prints the reset link straight
onto the screen. Nobody gets locked out. Set up email when you want the links to
reach a real inbox.

---

## The one thing that catches everyone

Gmail will not accept your normal Google password over SMTP. It never has for
this kind of application, and it never will. It answers with:

```
535, b'5.7.8 Username and Password not accepted'
```

What you need instead is an **App Password**: sixteen characters that Google
generates for one specific program. It is not the password you type into the
Google sign-in box. Getting this wrong is the cause of the overwhelming majority
of "my email is not working" reports.

---

## Step 1 — Turn on 2-Step Verification

Google only offers App Passwords on accounts that have 2-Step Verification
enabled. If you skip this step, the App Password page will simply tell you the
setting is not available, with no explanation.

Go to <https://myaccount.google.com/signinoptions/two-step-verification>, sign
in, and follow the prompts. Google will ask for a phone number and send you a
code. This takes about two minutes and you only ever do it once.

## Step 2 — Generate the App Password

Now go to <https://myaccount.google.com/apppasswords>.

Type a name for it — `ZamPredict` is a good choice; the name is only a label so
you can recognise and revoke it later — and press **Create**.

Google shows you a password in a yellow box, displayed as four groups of four
characters, like `abcd efgh ijkl mnop`. **Copy it now.** Google will not show it
to you a second time; if you lose it, delete that entry and create another.

The spaces are only there to make it readable. They are not part of the
password.

## Step 3 — Put it in your `.env` file

Open `.env` in your project folder (Notepad is fine on Windows) and fill in the
mail block:

```env
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USE_SSL=false
MAIL_USERNAME=your.address@gmail.com
MAIL_PASSWORD=abcdefghijklmnop
MAIL_DEFAULT_SENDER=ZamPredict <your.address@gmail.com>
MAIL_SUPPRESS_SEND=false
```

Four things to be careful about:

`MAIL_PASSWORD` is the sixteen characters with the spaces removed. ZamPredict
also strips the spaces for you if you paste `abcd efgh ijkl mnop` verbatim, but
type it without them and there is nothing to go wrong.

`MAIL_DEFAULT_SENDER` must contain the same address as `MAIL_USERNAME`. Gmail
refuses to send mail claiming to come from an address you have not proved you
own. The friendly name in front of the angle brackets can be anything.

`MAIL_SUPPRESS_SEND` must be `false`. When it is `true`, ZamPredict writes each
message to the log and reports success anyway — which looks precisely like a
working setup and is the second most common reason people think email is broken.

Do not wrap any value in quotes, and do not leave a trailing space at the end of
a line.

## Step 4 — Test it

With the virtual environment active, in your project folder:

```bash
flask mail-test --to your.address@gmail.com
```

The command prints every `MAIL_` setting it is actually using, flags anything
that looks wrong, then contacts Gmail and tries to deliver a real message. A
healthy run ends with:

```
✓ Delivered to your.address@gmail.com.
```

Check the inbox. First messages from a new sender very often land in **spam** —
look there before concluding anything failed.

If instead it fails, the command prints the exact SMTP error and what that error
usually means. The table below covers the ones you are likely to see.

You can also run `flask doctor`, which reports the same email section alongside
the database and model checks.

---

## Troubleshooting

| What you see | What it means | What to do |
|---|---|---|
| `535 Username and Password not accepted` | You used your Google account password, or an App Password with a typo, or one that has since been revoked. | Generate a fresh App Password at <https://myaccount.google.com/apppasswords> and paste the sixteen characters with no spaces. |
| App Password page says the option is unavailable | 2-Step Verification is not on for this account. | Turn it on at <https://myaccount.google.com/signinoptions/two-step-verification>, then return to the App Password page. |
| `Nothing was sent: the configuration is incomplete` | One of `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD` or `MAIL_DEFAULT_SENDER` is empty. | The command lists which. Fill them in and run it again. |
| `MAIL_SUPPRESS_SEND is true` warning; the app reports success but no mail arrives | Suppression is on, so messages are logged instead of sent. | Set `MAIL_SUPPRESS_SEND=false` in `.env` and restart the server. Changes to `.env` are only read at startup. |
| `Connection refused` | Nothing is listening on that host and port. | Check `MAIL_SERVER` and `MAIL_PORT` for typos — Gmail is `smtp.gmail.com` on `587`. |
| The command hangs, then `timed out` | Something between you and Gmail is blocking outbound port 587 — university, office and some ISP networks all do this. | Try a mobile hotspot to confirm. If that works, switch to `MAIL_PORT=465` with `MAIL_USE_SSL=true` and `MAIL_USE_TLS=false`, which some networks leave open. |
| `Name or service not known` | DNS cannot resolve the server name. | Check `MAIL_SERVER` spelling and that the machine is online. |
| `SMTPServerDisconnected`, or an SSL handshake error | The port and the encryption setting disagree. | Port 587 needs `MAIL_USE_TLS=true` and `MAIL_USE_SSL=false`. Port 465 needs the opposite. Never set both to `true`. |
| `Sender address refused` / `553` | `MAIL_DEFAULT_SENDER` is an address Gmail will not send as. | Make it the same address as `MAIL_USERNAME`. |
| Test message delivered, but reset emails still do not arrive | The running server started before you edited `.env`. | Stop it with `Ctrl+C` and run `python run.py` again. |
| Mail works but lands in spam | Normal for a brand-new Gmail sender. | Mark one message "Not spam"; later ones go to the inbox. |

---

## Resetting a password without any email at all

While `APP_ENV=development`, the forgot-password page does two extra things that
production never does: it shows you the reset link on the page itself, and it
tells you plainly if the mail configuration is broken and what to fix.

So you can always recover an account on your own machine:

1. Go to <http://localhost:5000/auth/forgot-password>.
2. Enter the account's email address and submit.
3. Click **Set a new password now** in the green panel that appears.

The link is single-use and expires after an hour, exactly as the emailed one
does. If you would rather not use the web page, the same message — link included
— is at the bottom of `var/logs/zampredict.log`.

---

## Using a provider other than Gmail

Only the first four settings change. Everything else in this guide still
applies, including the requirement that `MAIL_SUPPRESS_SEND` be `false`.

| Provider | `MAIL_SERVER` | `MAIL_PORT` | Encryption |
|---|---|---|---|
| Gmail | `smtp.gmail.com` | 587 | `MAIL_USE_TLS=true` |
| Outlook / Microsoft 365 | `smtp.office365.com` | 587 | `MAIL_USE_TLS=true` |
| Zoho Mail | `smtp.zoho.com` | 465 | `MAIL_USE_SSL=true` |
| Brevo (Sendinblue) | `smtp-relay.brevo.com` | 587 | `MAIL_USE_TLS=true` |
| Mailtrap (testing only) | `sandbox.smtp.mailtrap.io` | 2525 | `MAIL_USE_TLS=true` |

Providers built for applications — Brevo, Mailgun, SendGrid — issue an API key
that you use as `MAIL_PASSWORD`. They are worth considering if you ever deploy
ZamPredict somewhere public, because a personal Gmail account has a daily
sending cap of a few hundred messages.

---

## Security notes

`.env` holds a live credential. It is already listed in `.gitignore`; keep it
that way and never paste its contents into a chat, an email or a screenshot.

An App Password grants access to sending mail as you. If you think one has
leaked, go to <https://myaccount.google.com/apppasswords>, delete that entry,
and generate a new one — the old one stops working immediately and nothing else
about your account is affected.
