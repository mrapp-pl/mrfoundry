"""User interface languages and Qt translators.

English is the source language: every user-visible string in the code is English and is
wrapped in ``tr()``. Other languages come from Qt translation files in the ``i18n``
directory next to this module:

* ``mrfoundry_app_<lang>.ts`` is the editable XML source (committed),
* ``mrfoundry_app_<lang>.qm`` is the compiled binary that Qt loads (committed too, so the
  app runs straight from a checkout).

Regenerate both after changing a ``tr()`` string (from the repository root; lupdate reads
every module of the package, so strings in new modules are picked up too)::

    uv run pyside6-lupdate packages/mrf-app/src/mrfoundry/app/*.py \\
        -source-language en -target-language pl -no-obsolete -locations none \\
        -ts packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts
    # translate the new entries, e.g. with: uv run pyside6-linguist <the .ts file>
    uv run pyside6-lrelease packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts \\
        -qm packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.qm

The tests in ``tests/test_translations.py`` fail when the ``.ts`` file is out of date with the
code or when the ``.qm`` file does not match the ``.ts`` file.
"""

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QSettings, QTranslator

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

_APP_CATALOG_PREFIX = "mrfoundry_app_"
_QT_CATALOG = "qtbase"


def translation_source(language: str) -> Path:
    """Return the path of the ``.ts`` file for ``language``."""
    return TRANSLATIONS_DIR / f"{_APP_CATALOG_PREFIX}{language}.ts"


def translation_binary(language: str) -> Path:
    """Return the path of the compiled ``.qm`` file for ``language``."""
    return TRANSLATIONS_DIR / f"{_APP_CATALOG_PREFIX}{language}.qm"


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

    An unknown stored value falls back to the default language.
    """
    value = settings.value(LANGUAGE_SETTINGS_KEY)
    if isinstance(value, str) and value in SUPPORTED_LANGUAGES:
        return value
    return default_language()


def save_language(settings: QSettings, language: str) -> None:
    """Store ``language`` in ``settings`` so it is used on the next start."""
    _check_supported(language)
    settings.setValue(LANGUAGE_SETTINGS_KEY, language)
    settings.sync()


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
            path = translation_binary(language)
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
