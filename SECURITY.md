# Security

tiffin-box-guard is an offline tool: it reads the CSV files you point it at and
prints a report. It makes no network calls and stores nothing.

- Keep subscriber sheets with real phone numbers out of git.
- Reports mask phone numbers, but names and balances are still business data;
  share JSON/CSV output only with people who should see it.
- To report a vulnerability, open a GitHub issue without attaching real
  customer data, or contact the maintainer through the repository profile.
