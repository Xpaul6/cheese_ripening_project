"""Shared release-policy identifiers; importing these never loads model weights."""

RULES_VERSION = 2
REQUIRED_RISK_CHECKS = {
    "macro_f1_gain",
    "paired_f1_ci",
    "high_recall",
    "all_ages_high_recall",
    "all_ages_f1",
    "log_loss",
    "brier",
}
