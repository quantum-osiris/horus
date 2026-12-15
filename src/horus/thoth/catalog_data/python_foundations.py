# SPDX-FileCopyrightText: Copyright (c) 2021 Exercism
# SPDX-FileCopyrightText: Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: MIT
#
# Extracted and adapted from exercism/python (commit 127af2f03b60954cc46b155bb4ee09ac46849567):
#   exercises/practice/{two-fer,leap,isogram,pangram,hamming,rna-transcription,word-count,binary-search}
#
# Separation invariant for HORUS THOTH:
#   - `public_test_code` contains only a public smoke subset safe to expose in student lab dirs.
#   - `held_out_test_code` contains the full functional test suite used ONLY by independent grading.
#   - `reference_solution` contains `.meta/example.py` and is NEVER materialized in student lab dirs.

"""Self-contained MIT Exercism Python practice exercises for THOTH Python Foundations."""

from __future__ import annotations

from dataclasses import dataclass

EXERCISM_ATTRIBUTION: dict[str, str] = {
    "repository": "https://github.com/exercism/python",
    "commit_sha": "127af2f03b60954cc46b155bb4ee09ac46849567",
    "license_spdx": "MIT",
    "copyright": "Copyright (c) 2021 Exercism",
}


@dataclass(frozen=True)
class ExercismExercisePayload:
    """Self-contained exercise payload separating public lab assets from held-out evaluation."""

    slug: str
    module_name: str
    title: str
    skill_slug: str
    skill_name: str
    knowledge_slug: str
    level: str
    summary: str
    instruction_md: str
    starter_code: str
    public_test_code: str
    held_out_test_code: str
    reference_solution: str


PYTHON_FOUNDATIONS_EXERCISES: tuple[ExercismExercisePayload, ...] = (
    ExercismExercisePayload(
        slug="two-fer",
        module_name="two_fer",
        title="Two Fer",
        skill_slug="python-default-arguments-and-formatting",
        skill_name="Default Arguments and String Formatting",
        knowledge_slug="python-functions-and-strings",
        level="foundations",
        summary="Implement default function parameters and string interpolation.",
        instruction_md="""# Two Fer

Your task is to determine what you will say as you give away the extra cookie.

If you know the person's name (e.g. if they're named Do-yun), then you will say:

```text
One for Do-yun, one for me.
```

If you don't know the person's name, you will say _you_ instead.

```text
One for you, one for me.
```

Here are some examples:

| Name   | Dialogue                    |
| :----- | :-------------------------- |
| Alice  | One for Alice, one for me.  |
| Bohdan | One for Bohdan, one for me. |
|        | One for you, one for me.    |
| Zaphod | One for Zaphod, one for me. |
""",
        starter_code="""def two_fer(name):
    pass
""",
        public_test_code="""import unittest

from two_fer import two_fer


class TwoFerSmokeTest(unittest.TestCase):
    def test_no_name_given_smoke(self):
        self.assertEqual(two_fer(), "One for you, one for me.")

    def test_a_name_given_smoke(self):
        self.assertEqual(two_fer("Alice"), "One for Alice, one for me.")
""",
        held_out_test_code="""# Exercism Python two-fer functional test suite (MIT)
import unittest

from two_fer import (
    two_fer,
)


class TwoFerTest(unittest.TestCase):
    def test_no_name_given(self):
        self.assertEqual(two_fer(), "One for you, one for me.")

    def test_a_name_given(self):
        self.assertEqual(two_fer("Alice"), "One for Alice, one for me.")

    def test_another_name_given(self):
        self.assertEqual(two_fer("Bob"), "One for Bob, one for me.")
""",
        reference_solution="""def two_fer(name='you'):
    return f'One for {name}, one for me.'
""",
    ),
    ExercismExercisePayload(
        slug="leap",
        module_name="leap",
        title="Leap Year",
        skill_slug="python-boolean-predicates",
        skill_name="Boolean Logic and Divisibility Predicates",
        knowledge_slug="python-control-flow-and-logic",
        level="foundations",
        summary="Determine Gregorian leap years with exact boolean divisibility rules.",
        instruction_md="""# Leap

Your task is to determine whether a given year is a leap year.

A leap year (in the Gregorian calendar) occurs:
- In every year that is evenly divisible by 4.
- Unless the year is evenly divisible by 100, in which case it's only a leap year if the year is also evenly divisible by 400.
""",
        starter_code="""def leap_year(year):
    pass
""",
        public_test_code="""import unittest

from leap import leap_year


class LeapSmokeTest(unittest.TestCase):
    def test_common_year_smoke(self):
        self.assertIs(leap_year(2015), False)

    def test_divisible_by_4_smoke(self):
        self.assertIs(leap_year(1996), True)
""",
        held_out_test_code="""# Exercism Python leap functional test suite (MIT)
import unittest

from leap import (
    leap_year,
)


class LeapTest(unittest.TestCase):
    def test_year_not_divisible_by_4_in_common_year(self):
        self.assertIs(leap_year(2015), False)

    def test_year_divisible_by_2_not_divisible_by_4_in_common_year(self):
        self.assertIs(leap_year(1970), False)

    def test_year_divisible_by_4_not_divisible_by_100_in_leap_year(self):
        self.assertIs(leap_year(1996), True)

    def test_year_divisible_by_4_and_5_is_still_a_leap_year(self):
        self.assertIs(leap_year(1960), True)

    def test_year_divisible_by_100_not_divisible_by_400_in_common_year(self):
        self.assertIs(leap_year(2100), False)

    def test_year_divisible_by_100_but_not_by_3_is_still_not_a_leap_year(self):
        self.assertIs(leap_year(1900), False)

    def test_year_divisible_by_400_is_leap_year(self):
        self.assertIs(leap_year(2000), True)

    def test_year_divisible_by_400_but_not_by_125_is_still_a_leap_year(self):
        self.assertIs(leap_year(2400), True)

    def test_year_divisible_by_200_not_divisible_by_400_in_common_year(self):
        self.assertIs(leap_year(1800), False)
""",
        reference_solution="""def leap_year(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
""",
    ),
    ExercismExercisePayload(
        slug="isogram",
        module_name="isogram",
        title="Isogram",
        skill_slug="python-sets-and-character-normalization",
        skill_name="Sets and Case-Insensitive Character Filtering",
        knowledge_slug="python-collections-and-sets",
        level="foundations",
        summary="Detect repeating alphabetic characters while ignoring spaces and hyphens.",
        instruction_md="""# Isogram

Determine if a word or phrase is an isogram.

An isogram (also known as a "non-pattern word") is a word or phrase without a repeating letter, however spaces and hyphens are allowed to appear multiple times.

Examples of isograms:

- lumberjacks
- background
- downstream
- six-year-old

The word _isograms_, however, is not an isogram, because the s repeats.
""",
        starter_code="""def is_isogram(phrase):
    pass
""",
        public_test_code="""import unittest

from isogram import is_isogram


class IsogramSmokeTest(unittest.TestCase):
    def test_empty_string_smoke(self):
        self.assertIs(is_isogram(""), True)

    def test_isogram_smoke(self):
        self.assertIs(is_isogram("isogram"), True)

    def test_non_isogram_smoke(self):
        self.assertIs(is_isogram("eleven"), False)
""",
        held_out_test_code="""# Exercism Python isogram functional test suite (MIT)
import unittest

from isogram import (
    is_isogram,
)


class IsogramTest(unittest.TestCase):
    def test_empty_string(self):
        self.assertIs(is_isogram(""), True)

    def test_isogram_with_only_lower_case_characters(self):
        self.assertIs(is_isogram("isogram"), True)

    def test_word_with_one_duplicated_character(self):
        self.assertIs(is_isogram("eleven"), False)

    def test_word_with_one_duplicated_character_from_the_end_of_the_alphabet(self):
        self.assertIs(is_isogram("zzyzx"), False)

    def test_longest_reported_english_isogram(self):
        self.assertIs(is_isogram("subdermatoglyphic"), True)

    def test_word_with_duplicated_character_in_mixed_case(self):
        self.assertIs(is_isogram("Alphabet"), False)

    def test_word_with_duplicated_character_in_mixed_case_lowercase_first(self):
        self.assertIs(is_isogram("alphAbet"), False)

    def test_hypothetical_isogrammic_word_with_hyphen(self):
        self.assertIs(is_isogram("thumbscrew-japingly"), True)

    def test_hypothetical_word_with_duplicated_character_following_hyphen(self):
        self.assertIs(is_isogram("thumbscrew-jappingly"), False)

    def test_isogram_with_duplicated_hyphen(self):
        self.assertIs(is_isogram("six-year-old"), True)

    def test_made_up_name_that_is_an_isogram(self):
        self.assertIs(is_isogram("Emily Jung Schwartzkopf"), True)

    def test_duplicated_character_in_the_middle(self):
        self.assertIs(is_isogram("accentor"), False)

    def test_same_first_and_last_characters(self):
        self.assertIs(is_isogram("angola"), False)

    def test_word_with_duplicated_character_and_with_two_hyphens(self):
        self.assertIs(is_isogram("up-to-date"), False)
""",
        reference_solution="""def is_isogram(string):
    characters_lower = [char.lower() for char in string if char.isalpha()]
    return len(set(characters_lower)) == len(characters_lower)
""",
    ),
    ExercismExercisePayload(
        slug="pangram",
        module_name="pangram",
        title="Pangram",
        skill_slug="python-alphabet-membership",
        skill_name="Alphabet Coverage and Set Containment",
        knowledge_slug="python-collections-and-sets",
        level="foundations",
        summary="Verify complete 26-letter English alphabet coverage case-insensitively.",
        instruction_md="""# Pangram

Your task is to figure out if a sentence is a pangram.

A pangram is a sentence using every letter of the alphabet at least once.
It is case insensitive, so it doesn't matter if a letter is lower-case (e.g. `k`) or upper-case (e.g. `K`).

For this exercise, a sentence is a pangram if it contains each of the 26 letters in the English alphabet.
""",
        starter_code="""def is_pangram(sentence):
    pass
""",
        public_test_code="""import unittest

from pangram import is_pangram


class PangramSmokeTest(unittest.TestCase):
    def test_empty_sentence_smoke(self):
        self.assertIs(is_pangram(""), False)

    def test_pangram_smoke(self):
        self.assertIs(is_pangram("the quick brown fox jumps over the lazy dog"), True)
""",
        held_out_test_code="""# Exercism Python pangram functional test suite (MIT)
import unittest

from pangram import (
    is_pangram,
)


class PangramTest(unittest.TestCase):
    def test_empty_sentence(self):
        self.assertIs(is_pangram(""), False)

    def test_perfect_lower_case(self):
        self.assertIs(is_pangram("abcdefghijklmnopqrstuvwxyz"), True)

    def test_only_lower_case(self):
        self.assertIs(is_pangram("the quick brown fox jumps over the lazy dog"), True)

    def test_missing_the_letter_x(self):
        self.assertIs(
            is_pangram("a quick movement of the enemy will jeopardize five gunboats"),
            False,
        )

    def test_missing_the_letter_h(self):
        self.assertIs(is_pangram("five boxing wizards jump quickly at it"), False)

    def test_with_underscores(self):
        self.assertIs(is_pangram("the_quick_brown_fox_jumps_over_the_lazy_dog"), True)

    def test_with_numbers(self):
        self.assertIs(
            is_pangram("the 1 quick brown fox jumps over the 2 lazy dogs"), True
        )

    def test_missing_letters_replaced_by_numbers(self):
        self.assertIs(is_pangram("7h3 qu1ck brown fox jumps ov3r 7h3 lazy dog"), False)

    def test_mixed_case_and_punctuation(self):
        self.assertIs(is_pangram('"Five quacking Zephyrs jolt my wax bed."'), True)

    def test_a_m_and_a_m_are_26_different_characters_but_not_a_pangram(self):
        self.assertIs(is_pangram("abcdefghijklm ABCDEFGHIJKLM"), False)

    def test_sentence_without_lower_bound(self):
        self.assertIs(is_pangram("bcdefghijklmnopqrstuvwxyz"), False)

    def test_sentence_without_upper_bound(self):
        self.assertIs(is_pangram("abcdefghijklmnopqrstuvwxy"), False)
""",
        reference_solution="""from string import ascii_lowercase


def is_pangram(sentence):
    return all(char in sentence.lower() for char in ascii_lowercase)
""",
    ),
    ExercismExercisePayload(
        slug="hamming",
        module_name="hamming",
        title="Hamming Distance",
        skill_slug="python-sequence-zip-and-exceptions",
        skill_name="Parallel Sequence Iteration and ValueError Contracts",
        knowledge_slug="python-exceptions-and-sequences",
        level="intermediate",
        summary="Compute Hamming distance between DNA strands and raise ValueError on unequal length.",
        instruction_md="""# Hamming

Calculate the Hamming distance between two DNA strands.

We read DNA using the letters C, A, G and T.
Two strands might look like this:

    GAGCCTACTAACGGGAT
    CATCGTAATGACGGCCT
    ^ ^ ^  ^ ^    ^^

They have 7 differences, and therefore the Hamming distance is 7.

## Implementation notes

The Hamming distance is only defined for sequences of equal length, so an attempt to calculate it between sequences of different lengths should not work.

## Exception messages

This exercise requires raising `ValueError("Strands must be of equal length.")` when the strands are not the same length.
""",
        starter_code="""def distance(strand_a, strand_b):
    pass
""",
        public_test_code="""import unittest

from hamming import distance


class HammingSmokeTest(unittest.TestCase):
    def test_empty_strands_smoke(self):
        self.assertEqual(distance("", ""), 0)

    def test_different_strands_smoke(self):
        self.assertEqual(distance("GGACGGATTCTG", "AGGACGGATTCT"), 9)
""",
        held_out_test_code="""# Exercism Python hamming functional test suite (MIT)
import unittest

from hamming import (
    distance,
)


class HammingTest(unittest.TestCase):
    def test_empty_strands(self):
        self.assertEqual(distance("", ""), 0)

    def test_single_letter_identical_strands(self):
        self.assertEqual(distance("A", "A"), 0)

    def test_single_letter_different_strands(self):
        self.assertEqual(distance("G", "T"), 1)

    def test_long_identical_strands(self):
        self.assertEqual(distance("GGACTGAAATCTG", "GGACTGAAATCTG"), 0)

    def test_long_different_strands(self):
        self.assertEqual(distance("GGACGGATTCTG", "AGGACGGATTCT"), 9)

    def test_disallow_first_strand_longer(self):
        with self.assertRaises(ValueError) as err:
            distance("AATG", "AAA")

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "Strands must be of equal length.")

    def test_disallow_second_strand_longer(self):
        with self.assertRaises(ValueError) as err:
            distance("ATA", "AGTG")

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "Strands must be of equal length.")

    def test_disallow_empty_first_strand(self):
        with self.assertRaises(ValueError) as err:
            distance("", "G")

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "Strands must be of equal length.")

    def test_disallow_empty_second_strand(self):
        with self.assertRaises(ValueError) as err:
            distance("G", "")

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "Strands must be of equal length.")
""",
        reference_solution="""def distance(strand_a, strand_b):
    if len(strand_a) != len(strand_b):
        raise ValueError('Strands must be of equal length.')

    return sum(a_part != b_part for a_part, b_part in zip(strand_a, strand_b))
""",
    ),
    ExercismExercisePayload(
        slug="rna-transcription",
        module_name="rna_transcription",
        title="RNA Transcription",
        skill_slug="python-string-translation-maps",
        skill_name="Deterministic Character Translation Tables",
        knowledge_slug="python-functions-and-strings",
        level="foundations",
        summary="Translate DNA nucleotide sequences to their RNA complements.",
        instruction_md="""# RNA Transcription

Your task is to determine the RNA complement of a given DNA sequence.

Both DNA and RNA strands are a sequence of nucleotides.

The four nucleotides found in DNA are adenine (**A**), cytosine (**C**), guanine (**G**), and thymine (**T**).

The four nucleotides found in RNA are adenine (**A**), cytosine (**C**), guanine (**G**), and uracil (**U**).

Given a DNA strand, its transcribed RNA strand is formed by replacing each nucleotide with its complement:

- `G` -> `C`
- `C` -> `G`
- `T` -> `A`
- `A` -> `U`
""",
        starter_code="""def to_rna(dna_strand):
    pass
""",
        public_test_code="""import unittest

from rna_transcription import to_rna


class RnaTranscriptionSmokeTest(unittest.TestCase):
    def test_empty_rna_sequence_smoke(self):
        self.assertEqual(to_rna(""), "")

    def test_cytosine_to_guanine_smoke(self):
        self.assertEqual(to_rna("C"), "G")
""",
        held_out_test_code="""# Exercism Python rna-transcription functional test suite (MIT)
import unittest

from rna_transcription import (
    to_rna,
)


class RnaTranscriptionTest(unittest.TestCase):
    def test_empty_rna_sequence(self):
        self.assertEqual(to_rna(""), "")

    def test_rna_complement_of_cytosine_is_guanine(self):
        self.assertEqual(to_rna("C"), "G")

    def test_rna_complement_of_guanine_is_cytosine(self):
        self.assertEqual(to_rna("G"), "C")

    def test_rna_complement_of_thymine_is_adenine(self):
        self.assertEqual(to_rna("T"), "A")

    def test_rna_complement_of_adenine_is_uracil(self):
        self.assertEqual(to_rna("A"), "U")

    def test_rna_complement(self):
        self.assertEqual(to_rna("ACGTGGTCTTAA"), "UGCACCAGAAUU")
""",
        reference_solution="""DNA_TO_RNA = str.maketrans("AGCT", "UCGA")


def to_rna(dna_strand):
    return dna_strand.translate(DNA_TO_RNA)
""",
    ),
    ExercismExercisePayload(
        slug="word-count",
        module_name="word_count",
        title="Word Count",
        skill_slug="python-regex-tokenization-and-counters",
        skill_name="Regular Expression Tokenization and Frequency Counters",
        knowledge_slug="python-collections-and-sets",
        level="intermediate",
        summary="Tokenize subtitles with contractions and numbers into case-insensitive frequency maps.",
        instruction_md="""# Word Count

Your task is to count how many times each word occurs in a subtitle of a drama.

The subtitles from these dramas use only ASCII characters.
Contractions like _they're_ or _it's_ count as a single word; all other punctuation and whitespace separate words.
Numbers are considered words, and words are case insensitive.
""",
        starter_code="""def count_words(sentence):
    pass
""",
        public_test_code="""import unittest

from word_count import count_words


class WordCountSmokeTest(unittest.TestCase):
    def test_count_one_word_smoke(self):
        self.assertEqual(count_words("word"), {"word": 1})

    def test_normalize_case_smoke(self):
        self.assertEqual(count_words("go Go GO Stop stop"), {"go": 3, "stop": 2})
""",
        held_out_test_code="""# Exercism Python word-count functional test suite (MIT)
import unittest

from word_count import (
    count_words,
)


class WordCountTest(unittest.TestCase):
    def test_count_one_word(self):
        self.assertEqual(count_words("word"), {"word": 1})

    def test_count_one_of_each_word(self):
        self.assertEqual(count_words("one of each"), {"one": 1, "of": 1, "each": 1})

    def test_multiple_occurrences_of_a_word(self):
        self.assertEqual(
            count_words("one fish two fish red fish blue fish"),
            {"one": 1, "fish": 4, "two": 1, "red": 1, "blue": 1},
        )

    def test_handles_cramped_lists(self):
        self.assertEqual(count_words("one,two,three"), {"one": 1, "two": 1, "three": 1})

    def test_handles_expanded_lists(self):
        self.assertEqual(
            count_words("one,\\ntwo,\\nthree"), {"one": 1, "two": 1, "three": 1}
        )

    def test_ignore_punctuation(self):
        self.assertEqual(
            count_words("car: carpet as java: javascript!!&@$%^&"),
            {"car": 1, "carpet": 1, "as": 1, "java": 1, "javascript": 1},
        )

    def test_include_numbers(self):
        self.assertEqual(
            count_words("testing, 1, 2 testing"), {"testing": 2, "1": 1, "2": 1}
        )

    def test_normalize_case(self):
        self.assertEqual(count_words("go Go GO Stop stop"), {"go": 3, "stop": 2})

    def test_with_apostrophes(self):
        self.assertEqual(
            count_words("'First: don't laugh. Then: don't cry. You're getting it.'"),
            {
                "first": 1,
                "don't": 2,
                "laugh": 1,
                "then": 1,
                "cry": 1,
                "you're": 1,
                "getting": 1,
                "it": 1,
            },
        )

    def test_with_quotations(self):
        self.assertEqual(
            count_words("Joe can't tell between 'large' and large."),
            {"joe": 1, "can't": 1, "tell": 1, "between": 1, "large": 2, "and": 1},
        )

    def test_substrings_from_the_beginning(self):
        self.assertEqual(
            count_words("Joe can't tell between app, apple and a."),
            {
                "joe": 1,
                "can't": 1,
                "tell": 1,
                "between": 1,
                "app": 1,
                "apple": 1,
                "and": 1,
                "a": 1,
            },
        )

    def test_multiple_spaces_not_detected_as_a_word(self):
        self.assertEqual(
            count_words(" multiple   whitespaces"), {"multiple": 1, "whitespaces": 1}
        )

    def test_alternating_word_separators_not_detected_as_a_word(self):
        self.assertEqual(
            count_words(",\\n,one,\\n ,two \\n 'three'"), {"one": 1, "two": 1, "three": 1}
        )

    def test_quotation_for_word_with_apostrophe(self):
        self.assertEqual(count_words("can, can't, 'can't'"), {"can": 1, "can't": 2})

    def test_tabs(self):
        self.assertEqual(
            count_words(
                "rah rah ah ah ah\\troma roma ma\\tga ga oh la la\\twant your bad romance"
            ),
            {
                "rah": 2,
                "ah": 3,
                "roma": 2,
                "ma": 1,
                "ga": 2,
                "oh": 1,
                "la": 2,
                "want": 1,
                "your": 1,
                "bad": 1,
                "romance": 1,
            },
        )

    def test_non_alphanumeric(self):
        self.assertEqual(
            count_words("hey,my_spacebar_is_broken"),
            {"hey": 1, "my": 1, "spacebar": 1, "is": 1, "broken": 1},
        )

    def test_multiple_apostrophes_ignored(self):
        self.assertEqual(count_words("''hey''"), {"hey": 1})
""",
        reference_solution="""import re
from collections import Counter


WORDS = re.compile("[a-z0-9]+(['][a-z]+)?")


def count_words(text):
    return Counter(word.group(0) for word in WORDS.finditer(text.lower()))
""",
    ),
    ExercismExercisePayload(
        slug="binary-search",
        module_name="binary_search",
        title="Binary Search",
        skill_slug="python-binary-search-algorithms",
        skill_name="Divide-and-Conquer Binary Search",
        knowledge_slug="python-algorithms-and-search",
        level="intermediate",
        summary="Locate an item in a sorted list via iterative binary search or raise ValueError.",
        instruction_md="""# Binary Search

Your task is to implement a binary search algorithm.

A binary search algorithm finds an item in a list by repeatedly splitting it in half, only keeping the half which contains the item we're looking for.
Binary search only works when a list has been sorted.

## Exception messages

When the given value is not found within the array, raise `ValueError("value not in array")`.
""",
        starter_code="""def find(search_list, value):
    pass
""",
        public_test_code="""import unittest

from binary_search import find


class BinarySearchSmokeTest(unittest.TestCase):
    def test_single_element_smoke(self):
        self.assertEqual(find([6], 6), 0)

    def test_middle_element_smoke(self):
        self.assertEqual(find([1, 3, 4, 6, 8, 9, 11], 6), 3)
""",
        held_out_test_code="""# Exercism Python binary-search functional test suite (MIT)
import unittest

from binary_search import (
    find,
)


class BinarySearchTest(unittest.TestCase):
    def test_finds_a_value_in_an_array_with_one_element(self):
        self.assertEqual(find([6], 6), 0)

    def test_finds_a_value_in_the_middle_of_an_array(self):
        self.assertEqual(find([1, 3, 4, 6, 8, 9, 11], 6), 3)

    def test_finds_a_value_at_the_beginning_of_an_array(self):
        self.assertEqual(find([1, 3, 4, 6, 8, 9, 11], 1), 0)

    def test_finds_a_value_at_the_end_of_an_array(self):
        self.assertEqual(find([1, 3, 4, 6, 8, 9, 11], 11), 6)

    def test_finds_a_value_in_an_array_of_odd_length(self):
        self.assertEqual(
            find([1, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377, 634], 144), 9
        )

    def test_finds_a_value_in_an_array_of_even_length(self):
        self.assertEqual(find([1, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377], 21), 5)

    def test_identifies_that_a_value_is_not_included_in_the_array(self):
        with self.assertRaises(ValueError) as err:
            find([1, 3, 4, 6, 8, 9, 11], 7)

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "value not in array")

    def test_a_value_smaller_than_the_array_s_smallest_value_is_not_found(self):
        with self.assertRaises(ValueError) as err:
            find([1, 3, 4, 6, 8, 9, 11], 0)

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "value not in array")

    def test_a_value_larger_than_the_array_s_largest_value_is_not_found(self):
        with self.assertRaises(ValueError) as err:
            find([1, 3, 4, 6, 8, 9, 11], 13)

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "value not in array")

    def test_nothing_is_found_in_an_empty_array(self):
        with self.assertRaises(ValueError) as err:
            find([], 1)

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "value not in array")

    def test_nothing_is_found_when_the_left_and_right_bounds_cross(self):
        with self.assertRaises(ValueError) as err:
            find([1, 2], 0)

        self.assertEqual(type(err.exception), ValueError)
        self.assertEqual(err.exception.args[0], "value not in array")
""",
        reference_solution="""def find(search_list, value):
    low = 0
    high = len(search_list) - 1
    while low <= high:
        middle = (low + high) // 2
        if search_list[middle] > value:
            high = middle - 1
        elif search_list[middle] < value:
            low = middle + 1
        else:
            return middle
    raise ValueError('value not in array')
""",
    ),
)

_EXERCISE_BY_SLUG: dict[str, ExercismExercisePayload] = {
    item.slug: item for item in PYTHON_FOUNDATIONS_EXERCISES
}


def get_exercise_payload(slug: str) -> ExercismExercisePayload:
    """Return a built-in Exercism exercise payload by slug."""
    if slug not in _EXERCISE_BY_SLUG:
        raise KeyError(f"Unknown built-in Exercism exercise slug: {slug!r}")
    return _EXERCISE_BY_SLUG[slug]
