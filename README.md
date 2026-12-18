# Statement Tracker

A small private web app for your credit-card statements. Drop in a Scotia or Simplii PDF, check the lines, and it
files every purchase under the same sections and vendors as your monthly spreadsheet. It shows:

- which cards you need to pay, how much, and by when
- what leaves your bank account on pre-authorized payments
- your average monthly spending over the last 12 months, and the emergency-fund number that comes from it

Everything stays on your own server. Nothing is sent anywhere. Open it from your laptop, Windows tower or iPhone.

## How the numbers stay honest

Before anything is saved, each statement is checked against its own totals: previous balance - payments + charges =
new balance, every charge line adds up to the statement's purchases, and each card's lines match that card's sub-total.
If anything is off by even a cent, the import screen says which check failed and asks you to confirm.

A statement counts in the month it closes (the Oct 10 - Nov 9 statement is "November"), the same way your spreadsheet tabs work.

## Put it on Unraid

1. **Put the code on GitHub.** Make a new repository (private is fine), then from this folder:
   ```
   git init && git add . && git commit -m "Statement tracker"
   git branch -M main
   git remote add origin https://github.com/YOUR-NAME/statement-tracker.git
   git push -u origin main
   ```
   The `.gitignore` keeps PDFs, spreadsheets and the database out of GitHub.
2. **Let GitHub build the image.** Pushing runs the tests and publishes `ghcr.io/your-name/statement-tracker:latest`
   (Actions tab, about 2 minutes). The image holds only the app code, never your data.
3. **Let Unraid download it.** On GitHub open your profile > Packages > statement-tracker > Package settings and set
   visibility to *Public* (Unraid can't sign in to a private package without extra setup). If you'd rather not,
   skip steps 2-3 and use "Build it on Unraid" below.
4. **Add the container.** Unraid > Docker > Add Container:
   - Name: `statement-tracker`
   - Repository: `ghcr.io/your-name/statement-tracker:latest`
   - Port: host `8080` > container `8080`
   - Path: container `/data` > host `/mnt/user/appdata/statement-tracker`
   - Variable: `APP_PASSWORD` = a long password you choose
5. **Open it** at `http://YOUR-SERVER:8080` (or its Tailscale name). Sign in with the password.

If you forget to set `APP_PASSWORD`, a random one is generated on first start and written to the container log and to
`/data/initial_password.txt`.

### Build it on Unraid instead
Copy this folder to the server, then in that folder run `docker compose up -d --build` (edit the password in
`docker-compose.yml` first).

### Updating
Push to GitHub, wait for the build, then in Unraid click *Check for updates* > update on the container. Your data lives in
`/data`, so it's untouched.

## Using it away from home and on iPhone

You already run Tailscale, so install it on the phone and open `http://your-server-name:8080` in Safari.
Tap Share > **Add to Home Screen** and it opens like an app. For HTTPS (nicer, and some iOS features need it) run
`tailscale serve --bg 8080` on the server and use the https address it prints.
Don't forward the port on your router: this is meant to stay on your private network.

## First run

1. **Setup > Load history from your spreadsheet.** Choose your workbook, preview (the preview compares each section
   total with your sheet's own total), then import. Your month tabs become history and your bank-account rows become
   the bank-debit list. The "AMA house Insurance" row is split: Sept 2026 $2,997.00 becomes Car Insurance and the rest House Insurance.
2. **Import**: drop the next statements. Review the categories and save. Vendors you categorize are remembered.
3. **Months > (month) > Record this month's bank debits** adds your recurring bank payments to that month so the
   averages include them.
4. Mark cards paid on Home (this happens automatically when the next statement shows the payment).

When a statement is imported for a card and month, it replaces the hand-typed spreadsheet figures for that card and
month, so nothing is counted twice.

## How the emergency fund is worked out

This follows your Summary tab. Target = (average monthly **needs** over the last 12 months x 6) + **House Insurance** and
**Car Insurance**, each at its latest yearly payment plus 10%, added once on top (not averaged). The 12 months, 6 months and
10% are in Setup. A full-year average means lump sums such as vet bills count at one twelfth each; one-offs are included by default
(a higher target) and Setup can leave out the ones you flag. Insurance sits in the Insurance section, counted with wants like your
sheet, so it isn't double counted. Alberta Motor Association charges are never auto-filed: you pick house or car each year.
Type your emergency-fund account balance on Home and it shows how far along you are.

## Move this month

Home shows how much to put in each account: Joint chequing = cards still to pay + the bank debits paid from Joint; Personal
chequing = debits paid from Personal (the Solar Loan); Emergency fund = the gap to the target spread over the number of months in
Setup (12 by default). Each bank debit has a "Paid from" choice in Setup.

## Entering savings and other things not on a card

On a month's page, **Add an entry**: choose a category (for example Savings > Kirk or Steph), type the amount and an optional note. It counts in that month like a card charge and can be deleted from the category's list. Months still carrying your old spreadsheet totals keep those totals until a statement is imported for them.

## Merchants it already knows

Common merchants are built in as ordinary rules (see Setup > Vendor rules; edit or delete any): DoorDash, Uber Eats, Starbucks, Tim Hortons and other
fast food go to Take-Out, DAZN and other streaming to Subscription, Ticketmaster to Tickets, London Drugs next to Shoppers, fuel stations to Fuel, and more.
When no rule matches, words in the line are used to guess (VET goes to Cats > Vet, coffee, pizza or sushi to Take-Out). Guesses are marked "guess" on the review
screen. Anything it can't place is left for you, and the category picker offers the vendor's name ready to add as a new category. "Remember" turns your choice into a rule,
so the next statement sorts itself. New categories are created for the built-in merchants the first time they are needed.

## Backup and moving to a new container

Setup > Your data has **Download a backup** (one file with everything you entered), **Download transactions (CSV)** for a spreadsheet,
and **Restore**. To move or rebuild: start the new container, sign in, choose the backup file under Restore and confirm. Restore replaces
what is in the app and leaves a copy of the previous data in the data folder as `before-restore.db`. Your login password is not in the
backup, it comes from the container's APP_PASSWORD setting.

## Look and feel

The look is "Ledger": cream in light mode, charcoal in dark mode, with Fira Sans lettering (bundled, nothing is loaded from the internet). Setup > Appearance picks Light, Dark or Match my device, and the choice is saved on your server. On Home, tap any month in the chart to open it. When a statement line needs a category, tap the category button to search, or add a new category right there.

## Unused (where money leaks)

Each month: Unused = Income - Needs - Wants - Savings, the same as your sheet. Income is Kirk + Steph (typed on the month's page) plus
the Money Back items. Months imported from your workbook keep the sheet's own figures until a statement is imported for that month.
Home shows the average Unused, so you can see where money is leaking away.

## Limits to know about

- Reads Scotia and Simplii text PDFs. Other banks and scanned images aren't supported yet.
- Bank debits are a list you maintain; they aren't read from a bank statement yet.
- One shared password, no separate users.

## Development

```
pip install -r requirements.txt pytest httpx      # needs poppler-utils (pdftotext) installed
DATA_DIR=./data APP_PASSWORD=test uvicorn server.main:app --port 8080
python -m pytest -q tests                         # set TEST_PDF_DIR=/path/to/statements to also test real PDFs
```

## Sign-in, people and where files live

- Two people are created on first start: **Kirk** (administrator) and **Angela**. Each has a separate sheet (separate database file).
- First sign-in: type the username and the container's `APP_PASSWORD` as a setup code. The app then makes you choose your own password. Nobody types a password into chat.
- Kirk can add people, reset passwords and remove people under Setup. Removing someone moves their sheet to `removed/`, it is not deleted.
- Saved statement PDFs are in the data folder under `files/<name>/`. They are **not** inside the backup `.db` download, so back up the whole data folder too. Never commit `data/` to GitHub (it is in `.gitignore`).
- Setup has the menu position (left or top), account names and cash floats, and the e-transfer people list.
