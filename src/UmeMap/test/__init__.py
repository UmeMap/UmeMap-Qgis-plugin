# import qgis libs so that ve set the correct sip api version
# The tests of the pure modules must run without QGIS, so a missing qgis module is not an error here
try:
    import qgis   # pylint: disable=W0611  # NOQA
except ImportError:  # tests of pure modules run without QGIS
    pass
