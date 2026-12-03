# Use mysqlclient when it's installed; otherwise fall back to the pure-Python
# PyMySQL driver (no MySQL C libraries needed on macOS).
try:
    import MySQLdb  # noqa: F401
except ImportError:
    try:
        import pymysql

        pymysql.version_info = (2, 2, 7, "final", 0)  # satisfy Django's mysqlclient version check
        pymysql.install_as_MySQLdb()
    except ImportError:
        pass
