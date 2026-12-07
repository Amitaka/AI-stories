"""The fights the server keeps: foes on the table, blows by investigators and against them."""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import combat
from trpg import directives, make_sheet


class Fixed:
    """Dice that come up as told, in order; the last value repeats."""
    def __init__(self, *values):
        self.values = list(values)

    def randint(self, low, high):
        value = self.values.pop(0) if len(self.values) > 1 else self.values[0]
        return max(low, min(high, value))


def tags(text):
    return directives(text)[1]


class CombatTests(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.sheets = {'guest': make_sheet('格鬥家', '湊'), 'user': make_sheet('醫生', '阿澄')}

    def seats(self):
        alive = lambda seat: lambda: self.sheets[seat]['hp'] > 0
        return {'guest': (self.sheets['guest'], 'gpt', alive('guest')),
                'user': (self.sheets['user'], 'deepseek', alive('user')), 'host': 'claude'}

    def run_tags(self, text, *dice):
        found = tags(text)
        combat.validate(found, self.state.get('foes'), ('guest', 'user'))
        return combat.resolve(self.state, found, self.seats(), Fixed(*dice))

    def test_compound_damage_and_its_highest_faces(self):
        self.assertEqual(combat.roll_sum('1d6+1d4+1', Fixed(2)), 5)
        self.assertEqual(combat.roll_sum('１ｄ６＋1D4', Fixed(3)), 6)
        self.assertEqual(combat.roll_sum('1d10+1+1d6', top=True), 17)
        self.assertEqual(combat.roll_sum('1d3-5', Fixed(1)), 0)
        self.assertEqual(combat.roll_sum('4'), 4)
        for bad in ('', '1d6+', 'abc', '1d6++2', '1d2+1d2+1d2+1d2+1'):
            with self.assertRaises(ValueError):
                combat.roll_sum(bad, random.Random(0))

    def test_the_fight_tags_never_reach_what_is_spoken(self):
        said, found, _ = directives('[worry]\nあ\n啊\n<foe id="g1" name="食屍鬼甲" hp="13"/>\n<attack who="gpt" on="g1" skill="格鬥"/>')
        self.assertNotIn('<', said)
        self.assertEqual([name for name, _ in found], ['foe', 'attack'])

    def test_an_investigators_blow_takes_armor_off_and_fells(self):
        lines, told, fought = self.run_tags(
            '<foe id="g1" name="食屍鬼甲" hp="6" armor="1"/>\n<attack who="guest" on="g1" skill="格鬥" damage="1d3+1d4"/>', 40, 2, 3)
        self.assertTrue(fought)
        self.assertEqual(self.state['foes'][0]['hp'], 2)
        self.assertEqual((lines[0]['speaker'], lines[0]['zh']), ('gpt', '🎲 格鬥（80）→ 40　成功　食屍鬼甲 −4（重傷）（湊）'))
        self.assertIn('傷害 1d3+1d4 → 5，裝甲擋掉 1，食屍鬼甲 HP 6 → 2', told[0])
        self.assertEqual(combat.public(self.state['foes']), [{'name': '食屍鬼甲', 'state': '重傷'}])
        # A miss does nothing; a critical takes every die's highest face.
        lines, told, _ = self.run_tags('<attack who="guest" on="g1" skill="格鬥" damage="1d3"/>', 90)
        self.assertEqual(self.state['foes'][0]['hp'], 2)
        self.assertNotIn('−', lines[0]['zh'])
        _, told, _ = self.run_tags('<attack who="guest" on="g1" skill="格鬥" damage="1d3+1d4"/>', 2, 1, 1)
        self.assertEqual(self.state['foes'][0]['hp'], 0)
        self.assertIn('大成功，取最大值） → 7', told[0])
        self.assertIn('倒下了', told[0])
        self.assertFalse(combat.standing(self.state['foes']))

    def test_her_own_weapon_brings_its_skill_and_damage(self):
        sword = make_sheet('劍士', '燐')
        self.assertEqual([(w['name'], w['skill'], w['damage']) for w in sword['weapons']],
                         [('日本刀', '刀劍', '1d10+1d4'), ('徒手', '格鬥', '1d3+1d4')])
        # A gun gains nothing from a strong arm; a weak arm adds nothing to a blade.
        self.assertEqual({w['name']: w['damage'] for w in make_sheet('警察', '')['weapons']},
                         {'手槍': '1d10', '警棍': '1d6+1d4', '徒手': '1d3+1d4'})
        self.assertEqual(make_sheet('獵人', '')['weapons'][1]['damage'], '1d4+2')
        self.assertEqual(make_sheet('醫生', '')['weapons'], [{'name': '徒手', 'skill': '格鬥', 'damage': '1d3'}])
        self.sheets['guest'] = sword
        self.run_tags('<foe id="g1" name="甲" hp="40"/>')
        # Named: the sheet's skill and damage, whatever else the keeper wrote.
        lines, told, _ = self.run_tags('<attack who="guest" on="g1" weapon="日本刀" skill="格鬥" damage="99"/>', 50, 6, 2)
        self.assertIn('🎲 刀劍（85）→ 50　成功　甲 −8', lines[0]['zh'])
        # Nothing said: bare hands. Something picked up: the keeper's numbers.
        lines, _, _ = self.run_tags('<attack who="guest" on="g1"/>', 50, 2, 3)
        self.assertIn('🎲 格鬥（50）→ 50　成功　甲 −5', lines[0]['zh'])
        lines, _, _ = self.run_tags('<attack who="guest" on="g1" weapon="消防斧" skill="刀劍" damage="1d8"/>', 50, 7)
        self.assertIn('🎲 刀劍（85）→ 50　成功　甲 −7', lines[0]['zh'])
        # A sheet from before weapons were kept still fights.
        del sword['weapons']
        lines, _, _ = self.run_tags('<attack who="guest" on="g1" weapon="日本刀" skill="刀劍" damage="1d10"/>', 50, 4)
        self.assertIn('甲 −4', lines[0]['zh'])

    def test_a_foes_blow_is_dodged_once_a_round(self):
        text = ('<foe id="g1" name="甲" hp="10"/><foe id="g2" name="乙" hp="10"/>\n'
                '<strike by="g1" who="user" chance="45" damage="1d6+1d4"/>\n'
                '<strike by="g2" who="user" chance="45" damage="1d6"/>\n'
                '<strike by="g1" who="guest" chance="45" damage="1d6"/>')
        dodge = self.sheets['user']['skills']['閃避']
        # g1 hits, she dodges; g2 hits, no second dodge, 4 damage; g1 misses the other.
        lines, told, fought = self.run_tags(text, 30, dodge, 30, 4, 80)
        self.assertTrue(fought)
        self.assertEqual(self.sheets['user']['hp'], self.sheets['user']['hp_max'] - 4)
        self.assertEqual(self.sheets['guest']['hp'], self.sheets['guest']['hp_max'])
        self.assertEqual([l['speaker'] for l in lines], ['claude', 'deepseek', 'claude', 'deepseek', 'claude'])
        self.assertIn('閃避', lines[1]['zh'])
        self.assertNotIn('HP', lines[1]['zh'])
        self.assertTrue(lines[3]['zh'].startswith('HP −4'))
        self.assertIn('來不及再閃', told[1])
        self.assertIn('失敗', lines[4]['zh'])
        # Every roll line is one the page's dice can read.
        for line in lines:
            if line['zh'].startswith('🎲'):
                self.assertRegex(line['zh'], r'^🎲.*→\s*\d{1,3}\s*(大成功|大失敗|成功|失敗)')

    def test_the_fallen_neither_strike_nor_are_struck(self):
        self.sheets['user']['hp'] = 0
        lines, told, fought = self.run_tags(
            '<foe id="g1" name="甲" hp="3"/>\n<attack who="guest" on="g1" skill="格鬥" damage="5"/>\n'
            '<strike by="g1" who="guest" chance="90" damage="1d6"/>\n<attack who="user" on="g1" skill="格鬥"/>', 10)
        self.assertEqual(len(lines), 1)
        self.assertIn('已經倒下', told[1])
        self.assertEqual(self.sheets['guest']['hp'], self.sheets['guest']['hp_max'])
        self.state['foes'][0]['hp'] = 3
        _, told, fought = self.run_tags('<strike by="g1" who="user" chance="90" damage="1d6"/>', 10)
        self.assertFalse(fought)
        self.assertIn('已經退場', told[0])

    def test_foes_change_and_leave(self):
        self.run_tags('<foe id="g1" name="甲" hp="10"/><foe id="g2" name="乙" hp="10"/>')
        lines, told, fought = self.run_tags('<foe id="g1" change="-1d4"/>\n<foe id="g2" name="乙" hp="99"/>\n<foe id="g2" gone="yes"/>', 3)
        self.assertFalse(fought)
        self.assertEqual([(f['id'], f['hp']) for f in self.state['foes']], [('g1', 7)])
        self.assertEqual(lines[0]['speaker'], 'claude')
        self.run_tags('<foe id="all" gone="yes"/>')
        self.assertEqual(self.state['foes'], [])

    def test_what_cannot_be_carried_out_is_sent_back(self):
        self.run_tags('<foe id="g1" name="甲" hp="10"/>')
        for bad, why in (('<foe name="乙" hp="5"/>', 'id'), ('<foe id="g2" name="乙"/>', 'hp'), ('<foe id="g2" hp="5"/>', 'name'),
                         ('<attack who="guest" on="g9" skill="格鬥"/>', '場上對手的 id'),
                         ('<attack who="gpt" on="g1" skill="格鬥"/>', 'who'),
                         ('<attack who="guest" on="g1" skill="格鬥" damage="很痛"/>', 'damage'),
                         ('<strike by="g1" who="both" chance="40" damage="1d6"/>', 'who'),
                         ('<strike by="g1" who="user" damage="1d6"/>', 'chance'),
                         ('<strike by="g1" who="user" chance="40"/>', 'damage'),
                         ('<foe id="g1" change="很多"/>', 'change'),
                         ('<strike by="g1" who="user" chance="40" damage="1"/>' * (combat.MAX_STRIKES + 1), '最多')):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    combat.validate(tags(bad), self.state['foes'], ('guest', 'user'))
                self.assertIn(why, str(caught.exception))
        crowd = ''.join(f'<foe id="x{n}" name="群" hp="3"/>' for n in range(combat.MAX_FOES))
        with self.assertRaises(ValueError):
            combat.validate(tags(crowd), self.state['foes'], ('guest', 'user'))
        # A foe may come on and be struck in the same reply.
        combat.validate(tags('<foe id="g2" name="乙" hp="5"/><attack who="guest" on="g2" skill="格鬥"/>'), self.state['foes'], ('guest', 'user'))


if __name__ == '__main__':
    unittest.main()
