import pathlib, re, unittest

SERVER = pathlib.Path(__file__).parent


class EncodingTest(unittest.TestCase):
    """На Windows кодировка по умолчанию cp1251, поэтому текстовые файлы и вывод процессов всегда открываем как UTF-8."""

    def test_text_io_has_explicit_encoding(self):
        bad = []
        for path in sorted(SERVER.glob('*.py')):
            if path.name.startswith('test_'):
                continue
            for no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if re.search(r"\.read_text\((errors=[^)]*)?\)", line):
                    bad.append(f'{path.name}:{no}: {line.strip()}')
                if '.write_text(' in line and 'encoding=' not in line and "'utf-8')" not in line and '"utf-8")' not in line:
                    bad.append(f'{path.name}:{no}: {line.strip()}')
                if 'text=True' in line and 'encoding=' not in line:
                    bad.append(f'{path.name}:{no}: {line.strip()}')
        self.assertEqual(bad, [])

    def test_cp1251_bytes_are_the_reported_error(self):
        html = 'x' * 429 + 'Часть'
        with self.assertRaisesRegex(UnicodeDecodeError, "can't decode byte 0xd7 in position 429"):
            html.encode('cp1251').decode('utf-8')


if __name__ == '__main__':
    unittest.main()
