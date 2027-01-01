"""The protected class: what a candidate never changes, and its paths (GEN-R18, GEN-R46).

The fixtures are the specification's own paths: ``dev-org-specification.md``,
``spec/**``, ``suite/**`` and ``generations/**`` in every repository of dev-org
(GEN-R46, GEN-E16), with the ``*`` within a folder and ``**`` across folders of
DEL-E16. The tests pin that a changed path inside a class waits for the
operator (DEL-R22) and that the ``Kept apart`` line has exactly the two stable
words of GEN-R16.
"""

from __future__ import annotations

from dev_org.core.generation.switch import protected_paths as pp

# ---------------------------------------------------------------------------
# DEL-E16: ``*`` within one folder, ``**`` across folders
# ---------------------------------------------------------------------------


def test_a_literal_top_level_path_matches_its_name():
    assert pp.pattern_matches("dev-org-specification.md", "dev-org-specification.md") is True
    assert pp.pattern_matches("dev-org-specification.md", "spec.md") is False


def test_star_stays_within_one_folder():
    # ``spec/*.md`` matches a file directly under spec/ but not one nested.
    assert pp.pattern_matches("spec/*.md", "spec/generations.md") is True
    assert pp.pattern_matches("spec/*.md", "spec/nested/generations.md") is False


def test_double_star_crosses_folders():
    assert pp.pattern_matches("generations/**", "generations/2/record.txt") is True
    assert pp.pattern_matches("generations/**", "generations/record.txt") is True
    assert pp.pattern_matches("generations/**", "other/generations/2") is False


def test_spec_double_star_covers_any_depth():
    assert pp.pattern_matches("spec/**", "spec/generations.md") is True
    assert pp.pattern_matches("spec/**", "spec/surfaces/command-line.md") is True


# ---------------------------------------------------------------------------
# GEN-R46: the specification class covers the four dev-org paths
# ---------------------------------------------------------------------------


def test_the_classification_constant_covers_the_four_paths():
    assert pp.SPECIFICATION_PATHS == (
        "dev-org-specification.md",
        "spec/**",
        "suite/**",
        "generations/**",
    )


def test_each_of_the_four_is_protected():
    for path in (
        "dev-org-specification.md",
        "spec/generations.md",
        "spec/surfaces/command-line.md",
        "suite/reference/shop/cart.py",
        "generations/2/record.txt",
    ):
        assert pp.class_of(path) == ["specification"], path


def test_a_product_source_path_is_not_protected():
    assert pp.class_of("src/dev_org/cli.py") == []
    assert pp.class_of("tests/test_budget.py") == []
    assert pp.is_protected("src/dev_org/cli.py") is False


# ---------------------------------------------------------------------------
# DEL-R22: a change inside a class waits for the operator
# ---------------------------------------------------------------------------


def test_any_protected_lists_the_changed_paths_in_a_class():
    changed = ["src/dev_org/cli.py", "spec/generations.md", "README.md"]
    assert pp.any_protected(changed) == ["spec/generations.md"]


def test_a_change_naming_no_class_is_free_to_merge():
    changed = ["src/dev_org/cli.py", "tests/test_budget.py"]
    assert pp.any_protected(changed) == []


def test_a_custom_settings_mapping_is_honoured():
    classes = {"ci": [".github/**"]}
    assert pp.class_of(".github/workflows/checks.yml", classes) == ["ci"]
    assert pp.class_of("spec/generations.md", classes) == []


# ---------------------------------------------------------------------------
# GEN-R16: ``Kept apart`` has the two stable words
# ---------------------------------------------------------------------------


def test_kept_apart_words_are_the_two_of_gen_r16():
    assert pp.kept_apart_word(enforced=True) == "enforced"
    assert pp.kept_apart_word(enforced=False) == "told_only"
    assert set(pp.KEPT_APART_WORDS) == {"enforced", "told_only"}


# ---------------------------------------------------------------------------
# DEL-R22: protected_classes_for names the classes a change lands in
# ---------------------------------------------------------------------------


def test_protected_classes_for_names_the_matching_classes():
    # dev-org's own classes: specification covers the GEN-R46 paths.
    assert pp.protected_classes_for(["src/dev_org/cli.py"]) == []
    assert pp.protected_classes_for(["spec/surfaces/log.md"]) == ["specification"]
    # One class listed once, whatever the number of matching paths.
    assert pp.protected_classes_for(["spec/a.md", "generations/b.md"]) == ["specification"]
    # A custom settings mapping (DEL-E16) is honoured the same way.
    custom = {"blueprints": ("blueprints/**",), "suite": ("suite/**",)}
    assert pp.protected_classes_for(["blueprints/x.md", "suite/x.md"], classes=custom) == [
        "blueprints",
        "suite",
    ]


def test_a_leading_double_star_also_matches_a_file_at_the_top():
    assert pp.pattern_matches("**/secrets.toml", "secrets.toml")
    assert pp.pattern_matches("**/secrets.toml", "conf/deep/secrets.toml")
    assert not pp.pattern_matches("**/secrets.toml", "conf/secrets.toml.bak")


def test_a_middle_double_star_also_matches_no_folder_at_all():
    assert pp.pattern_matches("docs/**/rules.md", "docs/rules.md")
    assert pp.pattern_matches("docs/**/rules.md", "docs/a/b/rules.md")
    assert not pp.pattern_matches("docs/**/rules.md", "docsrules.md")


def test_a_trailing_double_star_still_needs_something_inside_the_folder():
    assert pp.pattern_matches("spec/**", "spec/generations.md")
    assert not pp.pattern_matches("spec/**", "spec")
