from typing import Literal

ParamMode = Literal["edit", "transfer", "raw"]
"""How a parameter change is applied: ``edit`` runs calculations and validations, ``transfer``
calculations only, ``raw`` stores the values as they are."""
