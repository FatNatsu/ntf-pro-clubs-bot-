import unittest
from unittest.mock import patch
import season


class GoldenAwardsTest(unittest.TestCase):
    def test_archive_uses_selected_season_and_separate_boards(self):
        player = dict(discord_id=11, goals=3, assists=2, pos="defender",
                      tackles=4, tackle_attempts=5, mom=1, rating=8)
        keeper = dict(player, discord_id=22, pos="goalkeeper", saves=7, clean_sheet=1)
        with patch("ea_stats.credited_lines", return_value={"credited": [player]}) as ntf, \
             patch("ea_stats._division_lines", return_value=[keeper]) as division:
            fields, found = season.golden_fields(9, 1)
        self.assertTrue(found)
        for source in (ntf, division):
            self.assertTrue(source.called)
            self.assertTrue(all(call.args == (9, 1) for call in source.call_args_list))
        self.assertEqual(fields[0][1].count("<@11>"), 4)
        self.assertIn("Golden Glove** — No qualifier", fields[0][1])
        self.assertIn("Golden Glove** — <@22>", fields[1][1])
        self.assertNotIn("<@11>", fields[1][1])

    def test_empty_season_has_no_winners(self):
        with patch("ea_stats.credited_lines", return_value={"credited": []}), \
             patch("ea_stats._division_lines", return_value=[]):
            fields, found = season.golden_fields(9, 1)
        self.assertFalse(found)
        self.assertEqual(sum(value.count("No qualifier") for _, value in fields), 10)
