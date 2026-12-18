# Running an honest campaign on Adal

A guide for organizers: volunteers, foundations, student groups. You need a Zcash wallet and 15 minutes.
Adal never asks for your seed phrase and cannot spend your money. Russian version:
[organizer-guide.ru.md](organizer-guide.ru.md).

1. **Create a separate wallet for the campaign** (check your wallet version first; Zingo and YWallet were not tested here; zecd for advanced
   users). Never use a personal wallet: the viewing key reveals the wallet's whole history. Write the
   seed phrase on paper. The wallet must be able to pay its own address with a memo; step 4 tests it.
2. **Export the viewing key** (UFVK, starts with `uview1`; Zingo: Settings → Export UFVK, YWallet:
   Backup, zecd: `zecd export-ufvk`) and note the wallet's birthday height (for a wallet created today,
   the form's suggestion is fine).
3. **Create the page**: "Start a campaign", fill in the title, description and goal, paste the UFVK and
   height. Adal shows the campaign address and opens the organizer tools.
4. **Claim the page**: in the organizer tools, under "Prove the campaign is yours", create the QR and pay it from the campaign wallet
   (0.0001 ZEC to itself). A block later the page shows "Verified organizer". Nobody else can do this.
5. **Share the link.** Donors press "Create payment QR" and pay from a compatible Zcash wallet.
6. **Spend only with an explanation** ("Pay a bill with an explanation"): recipient, amount, text, optional vote number and a receipt file
   (it stays on your device; only its SHA-256 goes into the memo). A payment to a transparent address
   (`t1…`) cannot carry a memo: explain it right after with "Explain an earlier payment".
7. **Donor votes**: question, 2–8 options, duration. Donors vote with signed payments, weighted by what
   they gave. Name the vote number when you spend on its result.
8. **News and the report**: news is marked as coming from the wallet owner. The report prints or saves as
   PDF, the CSV goes to your accountant, the RSS feed can be reposted to a Telegram channel.

Do not spend without an explanation (it turns red), do not send from a wallet that omits the outgoing
viewing key (the page shows a hidden outflow), and ask donors not to put names or phone numbers in
memos. Every transaction costs a network fee of about 0.0001–0.0003 ZEC; Adal itself is free software.
