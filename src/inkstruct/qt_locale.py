"""Load the packaged Simplified Chinese strings used by standard Qt widgets."""

from PySide6 import QtCore


def install_zh_cn(application):
    if getattr(application, "_inkstruct_translators", None) is not None:
        return
    folder = QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.TranslationsPath)
    translators = []
    for catalog in ("qtbase_zh_CN", "qtserialport_zh_CN"):
        translator = QtCore.QTranslator(application)
        if translator.load(catalog, folder):
            application.installTranslator(translator)
            translators.append(translator)
    application._inkstruct_translators = translators
