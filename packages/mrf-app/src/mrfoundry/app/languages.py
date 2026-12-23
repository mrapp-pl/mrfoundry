"""User interface languages and Qt translators.

English is the source language: every user-visible string in the code is English and is
wrapped in ``tr()``. Other languages come from Qt translation files in the ``i18n``
directory next to this module:

* ``mrfoundry_app_<lang>.ts`` is the editable XML source (committed),
* ``mrfoundry_app_<lang>.qm`` is the compiled binary that Qt loads. It is not committed: the
  build compiles it from the ``.ts`` file (see :mod:`mrfoundry.app.translation_build`), and
  :func:`ensure_translation_binary` compiles it on the fly in a checkout where it is missing
  or older than the ``.ts`` file.

Regenerate the ``.ts`` file after changing a ``tr()`` string (from the repository root;
lupdate reads every module of the package, so strings in new modules are picked up too)::

    uv run pyside6-lupdate packages/mrf-app/src/mrfoundry/app/*.py \\
        -source-language en -target-language pl -no-obsolete -locations none \\
        -ts packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts
    # translate the new entries, e.g. with: uv run pyside6-linguist <the .ts file>

The tests in ``tests/test_translations.py`` and ``tools/check_translations.py`` fail when the
``.ts`` file is out of date with the code or has untranslated entries.

When the chosen language cannot be written to the settings file (for example a read-only
configuration folder or a full disk), a warning names the file and the key. The language is
still switched: ``QSettings`` keeps it in memory for the rest of the session, but it is lost at
the next start. A save written after an earlier failure logs nothing, although the
``QSettings`` object keeps reporting that failure (see :func:`_sync`), as for the recent
projects in :mod:`mrfoundry.app.recent_projects`.
"""

import logging
import subprocess
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QSettings, QTranslator

from mrfoundry.app import translation_build
from mrfoundry.app.recent_projects import read_setting

SOURCE_LANGUAGE = "en"
"""Language of the strings in the code."""

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "pl")
"""Language codes the user can choose, in menu order."""

LANGUAGE_NAMES: dict[str, str] = {"en": "English", "pl": "Polski"}
"""Each language's name in that language (shown untranslated in the Language menu)."""

LANGUAGE_SETTINGS_KEY = "ui/language"
"""QSettings key that stores the chosen language code."""

TRANSLATIONS_DIR = Path(__file__).resolve().parent / "i18n"
"""Directory with the app's ``.ts`` and ``.qm`` files."""

_log = logging.getLogger(__name__)

_APP_CATALOG_PREFIX = "mrfoundry_app_"
_QT_CATALOG = "qtbase"


def translation_source(language: str) -> Path:
    """Return the path of the ``.ts`` file for ``language``."""
    return TRANSLATIONS_DIR / f"{_APP_CATALOG_PREFIX}{language}.ts"


def translation_binary(language: str) -> Path:
    """Return the path of the compiled ``.qm`` file for ``language``."""
    return TRANSLATIONS_DIR / f"{_APP_CATALOG_PREFIX}{language}.qm"


def ensure_translation_binary(language: str) -> Path:
    """Return the ``.qm`` file of ``language``, compiling it first when needed.

    The ``.qm`` file is compiled from the ``.ts`` file next to it when it is missing or older
    than that file and ``pyside6-lrelease`` is available (a development checkout). In the
    installed app there is no ``.ts`` file and the bundled ``.qm`` file is used as it is. A
    failed compilation is logged and leaves the file as it was; loading a missing file then
    fails as before.
    """
    binary = translation_binary(language)
    source = binary.with_suffix(".ts")
    if source.exists() and translation_build.is_stale(source, binary):
        try:
            translation_build.compile_translation(source, binary)
        except (OSError, subprocess.CalledProcessError) as error:
            _log.warning("cannot compile the translation %s: %s", source, error)
    return binary


def language_decimal_point(language: str) -> str:
    """Return the decimal separator of ``language``: ``","`` for Polish, ``"."`` for English.

    The desktop app shows its numbers with it (:mod:`mrfoundry.app.number_text`); the
    ``mrf`` command always prints a dot.
    """
    _check_supported(language)
    return QLocale(language).decimalPoint()


def default_language() -> str:
    """Return the language to use when the user has not chosen one yet.

    Polish when the system locale is Polish, English otherwise.
    """
    system = QLocale.system().name().split("_", maxsplit=1)[0]
    return system if system in SUPPORTED_LANGUAGES else SOURCE_LANGUAGE


def load_language(settings: QSettings) -> str:
    """Return the language stored in ``settings``, or the default one.

    An unknown stored value falls back to the default language, and so does a damaged entry
    that PySide cannot read (see :func:`mrfoundry.app.recent_projects.read_setting`).
    """
    value = read_setting(settings, LANGUAGE_SETTINGS_KEY)
    if isinstance(value, str) and value in SUPPORTED_LANGUAGES:
        return value
    return default_language()


def save_language(settings: QSettings, language: str) -> None:
    """Store ``language`` in ``settings`` so it is used on the next start.

    A failed write to the settings file logs a warning and returns normally.
    """
    _check_supported(language)
    settings.setValue(LANGUAGE_SETTINGS_KEY, language)
    _sync(settings, language)


def _sync(settings: QSettings, language: str) -> None:
    """Write ``settings`` to its file; log a warning when ``language`` did not reach it.

    The same rule as ``recent_projects._sync``: the status of a ``QSettings`` object keeps its
    first error for the life of the object, so when it is not ``NoError``, fresh settings on the
    same file decide. For an INI file they try to write the changes still pending again when
    they are created, so their status tells whether this write reached the file; where nothing
    is shared (the Windows registry), reading the language back does.
    """
    settings.sync()
    if settings.status() == QSettings.Status.NoError:
        return
    check = QSettings(settings.fileName(), settings.format())
    status = check.status()
    if status == QSettings.Status.NoError and (
        read_setting(check, LANGUAGE_SETTINGS_KEY) == language
    ):
        return
    if status == QSettings.Status.NoError:
        status = settings.status()
    _log.warning(
        "the settings file %s reports %s after saving the language (%s); "
        "the change may be lost at the next start",
        settings.fileName(),
        status.name,
        LANGUAGE_SETTINGS_KEY,
    )


def _check_supported(language: str) -> None:
    if language not in SUPPORTED_LANGUAGES:
        supported = ", ".join(SUPPORTED_LANGUAGES)
        raise ValueError(f"unsupported language {language!r}; expected one of: {supported}")


class LanguageSwitcher:
    """Install and swap the Qt translators of one application at runtime.

    Installing or removing a translator makes Qt send a ``LanguageChange`` event to every
    widget, which the widgets handle by calling their ``retranslate_ui()``.
    """

    def __init__(self, app: QCoreApplication) -> None:
        self._app = app
        self._translators: list[QTranslator] = []
        self._language = SOURCE_LANGUAGE

    @property
    def language(self) -> str:
        """The language currently in use."""
        return self._language

    def set_language(self, language: str) -> None:
        """Switch the user interface to ``language``.

        Raises:
            ValueError: ``language`` is not supported.
            FileNotFoundError: the compiled translation file is missing.
        """
        _check_supported(language)
        if language == self._language:
            return
        new_translators: list[QTranslator] = []
        if language != SOURCE_LANGUAGE:
            app_translator = QTranslator(self._app)
            path = ensure_translation_binary(language)
            if not app_translator.load(str(path)):
                raise FileNotFoundError(f"cannot load the translation file {path}")
            new_translators.append(app_translator)
            # Qt's own strings (standard buttons and dialogs); optional.
            qt_translator = QTranslator(self._app)
            qt_dir = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
            if qt_translator.load(f"{_QT_CATALOG}_{language}", qt_dir):
                new_translators.append(qt_translator)
        for translator in self._translators:
            self._app.removeTranslator(translator)
        for translator in new_translators:
            self._app.installTranslator(translator)
        self._translators = new_translators
        self._language = language
