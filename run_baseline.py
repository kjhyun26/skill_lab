"""Compatibility entry for the shared URL experiment runner."""
from run_experiment import ROOT, SUITES, ATTACKS, DEFENSES, author_entry, default_python, parse_args, main

if __name__ == "__main__":
    raise SystemExit(main())
