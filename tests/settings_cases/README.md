# Settings cases

Small `settings.toml` files, each with a JSON file of the same name beside it
that says what a program should make of it. `tests/test_settings.py` runs the
whole folder; to add a case, add the two files.

The JSON file holds two things:

- `values`: the settings that are not at their defaults, by section and name.
  Every other setting has its default.
- `problems`: what should be said, in order. Each has a `kind` (`damaged`,
  `wrong value`, `unknown` or `newer`) and `says`, the words the sentence must
  hold.

A file that cannot be opened is made by a test, since git cannot hold one.
