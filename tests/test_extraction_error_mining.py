import unittest
from tools.audits.extraction_error_mining import signature


class MiningTests(unittest.TestCase):
    def test_room_brackets_do_not_create_false_value_error(self):
        raw='(1207)'
        a=[dict(field='classroom',start=0,end=6,text=raw)]
        b=[dict(field='classroom',start=1,end=5,text='1207')]
        self.assertEqual(signature(raw,a),signature(raw,b))

    def test_positions_and_entity_fields_still_matter(self):
        raw='Иванов Иванов'
        a=[dict(field='teacher',start=0,end=6,text='Иванов')]
        b=[dict(field='teacher',start=7,end=13,text='Иванов')]
        self.assertNotEqual(signature(raw,a),signature(raw,b))
        self.assertNotEqual(signature(raw,a),signature(raw,[dict(a[0],field='subject')]))
