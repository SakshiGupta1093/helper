"""Per-platform form handlers used by fill.py. Each module exposes the same functions:

    open_form(page) -> Frame | None       find the application form (click "Apply" if needed)
    extract(frame) -> list[dict]          every field: key, kind, label, required, options, ...
    read_values(frame) -> list[dict]      same fields without opening dropdowns (for checking)
    apply_answer(frame, field, answer)    fill one field; raises FillError
    submit(page, frame) -> dict           click Submit, report the outcome
    outcome(page) -> dict                 report the outcome without clicking anything
    enter_code(page, frame, code) -> dict type an emailed security code, submit again

A handler with USER_SUBMITS = True (Lever) never presses the final Submit: submit() checks the
form and hands it to the user, and outcome() reads the result afterwards.

Multi-step platforms (iCIMS, Jobvite, UKG, Oracle) also expose:
    next_step(page, frame) -> dict        press the step's Next (never the final Submit)
    owns_tab(url, meta) -> bool           recognize the run's tab after its URL changed
    find_form(page, timeout_s) -> Frame   used for screenshots of a stopped step
"""

import importlib


class FillError(RuntimeError):
    """A field couldn't be filled as planned."""


SUPPORTED = ("greenhouse", "icims", "jobvite", "jazzhr", "ukg", "oracle", "workday", "ashby", "lever")


def load(platform: str):
    if platform not in SUPPORTED:
        raise FillError(f"form filling for '{platform}' isn't built yet (supported: {', '.join(SUPPORTED)})")
    return importlib.import_module(f"platforms.{platform}")
