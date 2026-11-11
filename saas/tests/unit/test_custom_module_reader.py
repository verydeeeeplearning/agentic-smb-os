"""Reading the folder of a customer module: what its manifest, its files and its tests say, without importing or running any of it."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from saas.domain.custom_module import CustomModuleFacts
from saas.infrastructure.custom_module_check import CustomModuleFolderReader, CustomModuleUnreadableError
from unittest import mock

NAME = 'customer_cafe001_loyalty'
TESTS = '''
from odoo.tests import TransactionCase


class TestLoyalty(TransactionCase):
    def test_one(self):
        pass

    def test_two(self):
        pass

    def helper(self):
        pass


class Plain:
    def test_not_a_case_of_a_test_class(self):
        pass


def test_a_function():
    pass
'''


def link(path, target, *, directory):
    """Make a symbolic link, or on Windows a junction when the account may not make symbolic links. False when neither works."""
    try:
        os.symlink(target, path, target_is_directory=directory)
        return True
    except OSError:
        pass
    if directory and os.name == 'nt':
        return subprocess.run(['cmd', '/c', 'mklink', '/J', str(path), str(target)], capture_output=True).returncode == 0
    return False


class FolderReaderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addons = Path(folder.name)
        self.reader = CustomModuleFolderReader()

    def make(self, manifest='{"name": "Loyalty", "depends": ["sale"], "data": ["views/a.xml"]}', files=None, name=NAME):
        module = self.addons / name
        module.mkdir(parents=True, exist_ok=True)
        if manifest is not None:
            (module / '__manifest__.py').write_text(manifest, encoding='utf-8')
        for relative, text in (files if files is not None else {'__init__.py': '', 'views/a.xml': '<odoo/>',
                                                               'tests/__init__.py': 'from . import test_loyalty\n',
                                                               'tests/test_loyalty.py': TESTS}).items():
            path = module / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        return module

    def test_a_module_that_follows_the_rules_is_read_as_its_manifest_and_its_files_say(self):
        facts = self.reader.read(self.make())
        self.assertEqual(facts, CustomModuleFacts(folder=NAME, name=NAME, depends=('sale',), installable=True, escaping_paths=(), test_cases=2))

    def test_a_manifest_without_dependencies_depends_on_base_like_odoo_says(self):
        self.assertEqual(self.reader.read(self.make(manifest='{"name": "Loyalty"}')).depends, ('base',))

    def test_installable_defaults_to_true_and_false_is_read_as_false(self):
        self.assertTrue(self.reader.read(self.make()).installable)
        self.assertFalse(self.reader.read(self.make(manifest='{"name": "L", "installable": False}')).installable)

    def test_only_test_methods_of_classes_with_a_base_in_files_named_test_star_in_the_tests_folder_are_counted(self):
        files = {'tests/__init__.py': 'from . import test_loyalty\nfrom .test_other import T\nfrom . import helpers\n', 'tests/test_loyalty.py': TESTS,
                 'tests/test_other.py': 'class T(TransactionCase):\n    def test_a(self): pass\n', 'tests/helpers.py': TESTS,
                 'test_outside.py': TESTS, 'static/test_data.py': TESTS}
        self.assertEqual(self.reader.read(self.make(files=files)).test_cases, 3)    # 2 of the first file, 1 of the second

    def test_a_test_file_that_the_tests_package_does_not_import_never_runs_and_is_not_counted(self):
        files = {'tests/__init__.py': 'from . import test_loyalty\n', 'tests/test_loyalty.py': TESTS,
                 'tests/test_other.py': 'class T(TransactionCase):\n    def test_a(self): pass\n'}
        self.assertEqual(self.reader.read(self.make(files=files, name='customer_cafe001_a')).test_cases, 2)
        self.assertEqual(self.reader.read(self.make(files={'tests/test_loyalty.py': TESTS}, name='customer_cafe001_b')).test_cases, 0)   # no tests/__init__.py
        self.assertEqual(self.reader.read(self.make(files={'tests/__init__.py': 'import os\n', 'tests/test_loyalty.py': TESTS},
                                                    name='customer_cafe001_c')).test_cases, 0)

    def test_no_tests_folder_a_file_that_is_not_python_and_a_file_that_does_not_parse_all_count_zero(self):
        self.assertEqual(self.reader.read(self.make(files={'__init__.py': ''})).test_cases, 0)
        self.assertEqual(self.reader.read(self.make(files={'tests/test_a.py': 'def test_a(:\n'})).test_cases, 0)

    def test_manifest_entries_that_lead_out_of_the_folder_are_reported_with_their_key(self):
        manifest = ('{"name": "L", "depends": ["sale"], "data": ["views/a.xml", "../sale/views/x.xml", "/etc/passwd", "C:/windows/x.xml", '
                    '"views/../../sale/y.xml", "views/*.xml"], "demo": ["demo/../../d.xml"], '
                    '"assets": {"web.assets_backend": ["customer_cafe001_loyalty/static/a.js", "../b.js", ("include", "web._assets_helpers")]}}')
        facts = self.reader.read(self.make(manifest=manifest))
        self.assertEqual(facts.escaping_paths, ('data: ../sale/views/x.xml', 'data: /etc/passwd', 'data: C:/windows/x.xml',
                                                'data: views/../../sale/y.xml', 'demo: demo/../../d.xml', 'assets: ../b.js'))

    def test_the_files_of_an_asset_bundle_may_be_written_as_a_set_like_odoo_modules_do(self):
        manifest = ('{"name": "L", "depends": ["sale"], "assets": {"web.assets_backend": {"customer_cafe001_loyalty/static/a.js", "../b.js", "../a.js"}, '
                    '"web.assets_frontend": ["customer_cafe001_loyalty/static/b.js"]}}')
        self.assertEqual(self.reader.read(self.make(manifest=manifest)).escaping_paths, ('assets: ../a.js', 'assets: ../b.js'))

    def test_a_link_to_a_file_or_a_folder_outside_the_module_is_reported_by_its_path(self):
        outside = self.addons / 'sale'
        (outside / 'static').mkdir(parents=True)
        (outside / 'file.py').write_text('x = 1', encoding='utf-8')
        module = self.make()
        if not link(module / 'static_link', outside / 'static', directory=True):
            self.skipTest('this account may not create links to folders')
        expected = ['static_link'] + (['linked.py'] if link(module / 'linked.py', outside / 'file.py', directory=False) else [])
        self.assertEqual(sorted(self.reader.read(module).escaping_paths), sorted(expected))

    def test_a_link_that_stays_inside_the_module_is_not_reported(self):
        module = self.make()
        if not link(module / 'alias_folder', module / 'views', directory=True):
            self.skipTest('this account may not create links to folders')
        self.assertEqual(self.reader.read(module).escaping_paths, ())

    def test_the_name_is_the_name_of_the_folder_because_odoo_names_a_module_after_its_folder(self):
        facts = self.reader.read(self.make(name='loyalty'))
        self.assertEqual((facts.folder, facts.name), ('loyalty', 'loyalty'))

    def test_a_folder_without_a_readable_manifest_is_an_error_and_never_an_empty_set_of_facts(self):
        for manifest in (None, '', 'not python (', '[1, 2]', '{"depends": "sale"}', '{"depends": [1]}', '{"data": "a.xml"}', '{"depends": ["sale"], "data": [5]}'):
            with self.subTest(manifest=manifest), self.assertRaises(CustomModuleUnreadableError):
                self.reader.read(self.make(manifest=manifest, name='customer_cafe001_bad'))
        with self.assertRaises(CustomModuleUnreadableError):
            self.reader.read(self.addons / 'no_such_folder')

    def test_nothing_in_the_module_is_executed(self):
        marker = self.addons / 'executed.txt'
        code = f"open({str(marker)!r}, 'w').write('x')\nclass T:\n    def test_a(self): pass\n"
        module = self.make(manifest='{"name": "L", "depends": ["sale"]}', files={'__init__.py': code, 'tests/test_a.py': code})
        self.reader.read(module)
        self.assertFalse(marker.exists())

    def test_a_folder_given_as_dot_or_dot_dot_has_the_name_of_the_folder_it_stands_for(self):
        module = self.make(name='customer_cafe001_dot')
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(module)
        self.assertEqual(self.reader.read(Path('.')).name, 'customer_cafe001_dot')
        os.chdir(module / 'views')
        self.assertEqual(self.reader.read(Path('..')).name, 'customer_cafe001_dot')

    def test_an_expression_nested_too_deeply_for_the_parser_is_unreadable_and_never_a_crash(self):
        deep = '1' + '+1' * 20000
        with self.assertRaises(CustomModuleUnreadableError):
            self.reader.read(self.make(manifest='{"name": "L", "x": %s}' % deep, name='customer_cafe001_deepm'))
        files = {'tests/__init__.py': 'from . import test_a\n', 'tests/test_a.py': f'x = {deep}\n'}
        self.assertEqual(self.reader.read(self.make(files=files, name='customer_cafe001_deept')).test_cases, 0)
        self.assertEqual(self.reader.read(self.make(files={'tests/__init__.py': f'x = {deep}\n'}, name='customer_cafe001_deepi')).test_cases, 0)

    def test_a_file_name_with_two_dots_inside_it_is_not_a_way_out_of_the_folder(self):
        manifest = '{"name": "L", "depends": ["sale"], "data": ["views/report..xml", "views/..hidden/a.xml"]}'
        self.assertEqual(self.reader.read(self.make(manifest=manifest)).escaping_paths, ())

    def test_a_path_written_with_backslashes_is_read_like_one_written_with_slashes(self):
        manifest = r'{"name": "L", "depends": ["sale"], "data": ["views\\..\\..\\sale\\x.xml", "\\etc\\passwd"]}'
        self.assertEqual(self.reader.read(self.make(manifest=manifest)).escaping_paths,
                         ('data: views\\..\\..\\sale\\x.xml', 'data: \\etc\\passwd'))

    def test_a_link_inside_a_pycache_folder_is_not_reported_because_that_folder_is_not_read(self):
        outside = self.addons / 'sale'
        (outside / 'static').mkdir(parents=True)
        module = self.make()
        (module / '__pycache__').mkdir()
        if not link(module / '__pycache__' / 'cached', outside / 'static', directory=True):
            self.skipTest('this account may not create links to folders')
        self.assertEqual(self.reader.read(module).escaping_paths, ())

    def test_the_links_are_looked_at_and_not_followed(self):
        module = self.make()
        with mock.patch('os.walk', wraps=os.walk) as walk:
            self.reader.read(module)
        self.assertTrue(walk.call_args_list)
        self.assertTrue(all(call.kwargs.get('followlinks') is False for call in walk.call_args_list))

    def test_a_file_whose_real_path_is_outside_the_module_is_reported_with_its_own_path(self):
        module = self.make()
        copy = module / 'views_copy.xml'
        copy.write_text('<odoo/>', encoding='utf-8')
        target = self.addons / 'sale' / 'views.xml'
        target.parent.mkdir()
        target.write_text('<odoo/>', encoding='utf-8')
        real = os.path.realpath
        with mock.patch('os.path.realpath', lambda path, *args, **kwargs: str(target) if Path(path).name == copy.name else real(path, *args, **kwargs)):
            self.assertEqual(self.reader.read(module).escaping_paths, ('views_copy.xml',))

    def test_a_test_file_imported_from_the_parent_package_is_not_imported_by_the_tests_package(self):
        files = {'tests/__init__.py': 'from .. import test_loyalty\n', 'tests/test_loyalty.py': TESTS}
        self.assertEqual(self.reader.read(self.make(files=files)).test_cases, 0)

    def test_test_methods_in_camel_case_and_async_test_methods_are_counted_as_the_test_runner_finds_them(self):
        source = 'class T(Base):\n    def testCamelCase(self): pass\n    async def test_async(self): pass\n    async def helper(self): pass\n'
        files = {'tests/__init__.py': 'from . import test_a\n', 'tests/test_a.py': source}
        self.assertEqual(self.reader.read(self.make(files=files)).test_cases, 2)

    def test_a_manifest_may_write_its_lists_as_tuples(self):
        facts = self.reader.read(self.make(manifest='{"name": "L", "depends": ("sale", "mail"), "data": ("views/a.xml", "../x.xml")}'))
        self.assertEqual((facts.depends, facts.escaping_paths), (('sale', 'mail'), ('data: ../x.xml',)))

    def test_a_path_that_is_not_a_folder_says_so(self):
        with self.assertRaises(CustomModuleUnreadableError) as caught:
            self.reader.read(self.addons / 'no_such_folder')
        self.assertIn('not a folder', str(caught.exception))

    def test_the_escaping_files_of_an_asset_set_come_in_a_fixed_order(self):
        names = ', '.join(f'"../a{number}.js"' for number in range(10))
        manifest = '{"name": "L", "depends": ["sale"], "assets": {"web.assets_backend": {%s}}}' % names
        self.assertEqual(self.reader.read(self.make(manifest=manifest)).escaping_paths, tuple(f'assets: ../a{number}.js' for number in range(10)))



class ProcessEffectsTest(unittest.TestCase):
    """What a module does to the process it runs in, read as syntax. The hazard is real: a module installed for one customer that
    replaced odoo.tools.float_round changed the rounding of every other customer served by the same process."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addons = Path(folder.name)
        self.reader = CustomModuleFolderReader()

    def effects(self, source, relative='models/patch.py', manifest='{"name": "L", "depends": ["base"]}', extra=None):
        module = self.addons / NAME
        for path, text in {'__manifest__.py': manifest, relative: source, **(extra or {})}.items():
            target = module / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding='utf-8')
        return [(effect.rule, effect.where) for effect in self.reader.read(module).process_effects]

    def test_an_ordinary_model_has_no_effect_on_the_process(self):
        source = ('from odoo import fields, models\n\n\nclass Partner(models.Model):\n    _inherit = "res.partner"\n    code = fields.Char()\n\n'
                  '    def write(self, values):\n        self.code = "x"\n        self.env.context["a"] = 1\n        values["b"] = 2\n        return super().write(values)\n')
        self.assertEqual(self.effects(source), [])

    def test_a_replaced_function_of_an_imported_module_is_seen_wherever_the_assignment_stands(self):
        for source in ('import odoo.tools\nodoo.tools.float_round = lambda *a, **k: 1\n',
                       'from odoo import tools\ntools.float_round = None\n',
                       'import sys\nsys.modules["x"] = None\n',
                       'import os\nos.environ["A"] = "b"\n',
                       'import odoo.tools\ntry:\n    pass\nexcept ValueError:\n    odoo.tools.float_round = None\n',
                       'import odoo.tools\nif True:\n    odoo.tools.float_round = None\n',
                       'import odoo.tools\ndel odoo.tools.float_round\n'):
            with self.subTest(source=source):
                self.assertEqual([rule for rule, _where in self.effects(source)], ['patch_assign'])

    def test_the_place_names_the_file_the_line_and_the_target(self):
        self.assertEqual(self.effects('import odoo.tools\n\nodoo.tools.float_round = None\n'), [('patch_assign', 'models/patch.py:3 odoo.tools.float_round')])

    def test_a_call_that_changes_the_process_is_seen(self):
        for source in ('import sys\nsys.path.append("x")\n',
                       'import warnings\nwarnings.filterwarnings("ignore")\n',
                       'import logging\nlogging.getLogger("x").setLevel(10)\n',
                       '_logger = None\n_logger.setLevel(10)\n',
                       'from odoo.tools import SHARED\nSHARED.append("x")\n',
                       'import odoo.tools\nsetattr(odoo.tools, "float_round", None)\n'):
            with self.subTest(source=source):
                self.assertEqual([rule for rule, _where in self.effects(source)], ['patch_call'])

    def test_the_same_change_hidden_in_a_function_is_seen_too(self):
        self.assertEqual([rule for rule, _where in self.effects('import odoo.tools\n\n\ndef late():\n    vars(odoo.tools)["float_round"] = 1\n')],
                         ['patch_assign_late'])
        self.assertEqual([rule for rule, _where in self.effects('import odoo.tools\n\n\ndef late():\n    odoo.tools.float_round = 1\n')],
                         ['patch_assign_late'])
        self.assertEqual([rule for rule, _where in self.effects('import odoo.tools\n\n\ndef late():\n    setattr(odoo.tools, "float_round", 1)\n')],
                         ['patch_call_late'])

    def test_what_a_request_or_a_local_object_gets_is_not_a_change_of_the_process(self):
        source = ('from odoo.http import request\nimport json\n\n\ndef handler(self):\n    request.session["a"] = 1\n    data = json.loads("{}")\n'
                  '    data["a"] = 1\n    self.cache = {}\n    self.cache["b"] = 2\n')
        self.assertEqual(self.effects(source), [])

    def test_code_that_builds_code_cannot_be_followed_and_is_reported(self):
        for source in ('exec("x = 1")\n', 'eval("1")\n', 'compile("1", "f", "eval")\n', '__import__("odoo.tools")\n', 'import ctypes\n',
                       'import subprocess\n', 'import os\nos.system("x")\n', 'import importlib\nimportlib.import_module("x")\n'):
            with self.subTest(source=source):
                self.assertIn('dynamic_code', [rule for rule, _where in self.effects(source)])

    def test_the_hook_the_server_calls_when_it_imports_the_module_is_reported(self):
        found = self.effects('def patch():\n    pass\n', manifest='{"name": "L", "depends": ["base"], "post_load": "patch"}')
        self.assertEqual(found, [('process_hook', '__manifest__.py post_load: patch')])

    def test_the_tests_and_the_static_files_are_not_read_and_a_file_that_does_not_parse_is_reported(self):
        patch = 'import odoo.tools\nodoo.tools.float_round = None\n'
        self.assertEqual(self.effects('x = 1\n', extra={'tests/test_a.py': patch, 'static/src/a.py': patch}), [])
        self.assertEqual(self.effects('def (\n'), [('unreadable_code', 'models/patch.py')])

    def test_code_nested_too_deeply_for_the_parser_and_bytes_that_are_not_text_are_reported_and_not_skipped(self):
        self.assertEqual(self.effects('x = 1' + '+1' * 20000 + '\n'), [('unreadable_code', 'models/patch.py')])
        self.effects('x = 1\n')
        (self.addons / NAME / 'models' / 'latin.py').write_bytes('# café\n'.encode('latin-1'))
        found = [(effect.rule, effect.where) for effect in self.reader.read(self.addons / NAME).process_effects]
        self.assertEqual(found, [('unreadable_code', 'models/latin.py')])

    def test_an_entry_named_like_code_that_cannot_be_read_is_reported_and_does_not_stop_the_check(self):
        self.effects('x = 1\n')
        (self.addons / NAME / 'models' / 'folder.py').mkdir()  # reading it raises OSError on every platform
        found = [(effect.rule, effect.where) for effect in self.reader.read(self.addons / NAME).process_effects]
        self.assertEqual(found, [('unreadable_code', 'models/folder.py')])

    def test_the_findings_come_in_the_order_of_the_files_and_of_the_lines(self):
        found = self.effects('import odoo.tools\nodoo.tools.a = 1\nodoo.tools.b = 2\n', relative='models/b.py',
                             extra={'models/a.py': 'import os\nos.environ["A"] = "b"\n'})
        self.assertEqual([where for _rule, where in found], ['models/a.py:2 os.environ[\'A\']', 'models/b.py:2 odoo.tools.a', 'models/b.py:3 odoo.tools.b'])

    def rules(self, source):
        return [rule for rule, _where in self.effects(source)]

    def test_a_change_hidden_in_an_async_function_is_late_like_one_in_a_function(self):
        self.assertEqual(self.rules('import odoo.tools\n\n\nasync def late():\n    odoo.tools.float_round = 1\n'), ['patch_assign_late'])

    def test_a_change_in_a_finally_or_an_else_block_runs_when_the_file_is_imported(self):
        for source in ('import odoo.tools\ntry:\n    pass\nfinally:\n    odoo.tools.float_round = None\n',
                       'import odoo.tools\nif False:\n    pass\nelse:\n    odoo.tools.float_round = None\n',
                       'import odoo.tools\nfor _ in ():\n    pass\nelse:\n    odoo.tools.float_round = None\n',
                       'import odoo.tools\ntry:\n    pass\nexcept ValueError:\n    pass\nelse:\n    odoo.tools.float_round = None\n'):
            with self.subTest(source=source):
                self.assertEqual(self.rules(source), ['patch_assign'])

    def test_a_container_that_belongs_to_the_module_itself_is_not_the_process(self):
        self.assertEqual(self.effects('_CACHE = []\n_CACHE.append(1)\n_SEEN = set()\n_SEEN.add(2)\n_NAMES = {}\n_NAMES.setdefault("a", 1)\n'), [])

    def test_every_method_that_changes_a_container_of_an_imported_module_is_seen(self):
        for method in ('append', 'extend', 'insert', 'update', 'add', 'setdefault', 'pop', 'remove', 'discard', 'clear'):
            with self.subTest(method=method):
                self.assertEqual(self.rules(f'from odoo.tools import SHARED\nSHARED.{method}("x")\n'), ['patch_call'])

    def test_every_call_that_changes_the_process_is_seen(self):
        calls = (('import sys', 'sys.path.append("x")'), ('import sys', 'sys.path.insert(0, "x")'), ('import sys', 'sys.path.extend(["x"])'),
                 ('import sys', 'sys.setrecursionlimit(10)'), ('import sys', 'sys.setswitchinterval(1)'), ('import os', 'os.putenv("A", "b")'),
                 ('import os', 'os.unsetenv("A")'), ('import os', 'os.chdir("x")'), ('import os', 'os.umask(0)'),
                 ('import os', 'os.environ.update({})'), ('import os', 'os.environ.setdefault("A", "b")'),
                 ('import warnings', 'warnings.filterwarnings("ignore")'), ('import warnings', 'warnings.simplefilter("ignore")'),
                 ('import socket', 'socket.setdefaulttimeout(1)'), ('import locale', 'locale.setlocale(locale.LC_ALL, "C")'),
                 ('import signal', 'signal.signal(2, print)'), ('import atexit', 'atexit.register(print)'),
                 ('import logging', 'logging.basicConfig()'), ('import logging', 'logging.disable(10)'),
                 ('import importlib', 'importlib.reload(importlib)'), ('from gevent import monkey', 'monkey.patch_all()'),
                 ('import gevent.monkey', 'gevent.monkey.patch_all()'))
        for statement, call in calls:
            with self.subTest(call=call):
                self.assertIn('patch_call', self.rules(f'{statement}\n{call}\n'))

    def test_every_way_of_writing_an_assignment_to_an_imported_module_is_seen(self):
        for source in ('import odoo.tools\nodoo.tools.counter += 1\n', 'import odoo.tools\nodoo.tools.limit: int = 1\n',
                       'import os\n[os.environ["A"], _unused] = "b", "c"\n', 'import os\n(os.environ["A"], _unused) = "b", "c"\n',
                       'import odoo.tools as tools\ntools.float_round = None\n', 'from odoo import tools as t\nt.float_round = None\n'):
            with self.subTest(source=source):
                self.assertEqual(self.rules(source), ['patch_assign'])

    def test_deleting_an_attribute_of_an_imported_module_is_seen_at_import_time_and_inside_a_function(self):
        self.assertEqual(self.rules('import odoo.tools\ndelattr(odoo.tools, "float_round")\n'), ['patch_call'])
        self.assertEqual(self.rules('import odoo.tools\n\n\ndef late():\n    delattr(odoo.tools, "float_round")\n'), ['patch_call_late'])

    def test_a_change_of_the_module_namespace_through_globals_is_seen_inside_a_function(self):
        self.assertEqual(self.rules('import odoo.tools\n\n\ndef late():\n    globals()["float_round"] = 1\n'), ['patch_assign_late'])

    def test_the_findings_of_one_file_come_in_the_order_of_their_lines(self):
        found = self.effects('import odoo.tools\n\n\ndef late():\n    exec("1")\n\n\nodoo.tools.a = 1\n')
        self.assertEqual(found, [('dynamic_code', "models/patch.py:5 exec('1')"), ('patch_assign', 'models/patch.py:8 odoo.tools.a')])

    def test_the_files_come_in_the_order_of_their_paths_whatever_order_the_file_system_lists_them(self):
        real = Path.rglob
        extra = {'models/a.py': 'import os\nos.environ["A"] = "b"\n'}
        with mock.patch.object(Path, 'rglob', lambda self, pattern: iter(sorted(real(self, pattern), reverse=True))):
            found = self.effects('import odoo.tools\nodoo.tools.a = 1\n', relative='models/b.py', extra=extra)
        self.assertEqual([where.split(':')[0] for _rule, where in found], ['models/a.py', 'models/b.py'])

    def test_the_code_of_a_finding_is_cut_at_80_characters(self):
        found = self.effects('import os\nos.putenv("A", "' + 'x' * 100 + '")\n')
        self.assertEqual(len(found[0][1].split(' ', 1)[1]), 80)

    def test_a_source_that_declares_its_encoding_is_read_with_it(self):
        self.effects('x = 1\n')
        source = '# -*- coding: latin-1 -*-\n# café\nimport os\nos.environ["A"] = "b"\n'.encode('latin-1')
        (self.addons / NAME / 'models' / 'latin.py').write_bytes(source)
        found = [(effect.rule, effect.where) for effect in self.reader.read(self.addons / NAME).process_effects]
        self.assertEqual(found, [('patch_assign', "models/latin.py:4 os.environ['A']")])


if __name__ == '__main__':
    unittest.main()
