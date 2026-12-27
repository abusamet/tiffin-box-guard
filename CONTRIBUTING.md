# Contributing

Thanks for helping tiffin-box-guard.

1. Fork the repository and create a branch.
2. Keep the core standard-library only and deterministic; money stays integer taka.
3. Add a test for every new flag or parsing rule in `tests/`.
4. Run `python -m unittest discover -s tests -v` before opening a pull request.
5. Never commit real customer names, phone numbers or payment transaction ids;
   sample data must be obviously fictional.
