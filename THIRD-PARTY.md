# Bundled components and artwork

Ocoos DB source code is released under Apache 2.0. Bundled upstream binaries, fonts, and libraries retain their respective licenses. Runtime archives retain their upstream license and notices. Python package metadata and license files ship in the app's runtime packages. The driver manifest records the exact upstream JAR, version, digest, and license.

| Component | Upstream |
| --- | --- |
| Electron / Chromium | [Electron releases and sources](https://github.com/electron/electron/releases/tag/v45.6.1). Electron is MIT. Its packaged Chromium notices list the licenses for Chromium and dependencies. |
| CPython and SQLite | [Python Build Standalone](https://github.com/astral-sh/python-build-standalone/releases/tag/20261201), [CPython sources and license](https://github.com/python/cpython/tree/v3.12.16), [SQLite public domain dedication](https://sqlite.org/copyright.html). |
| Temurin Java 21 | [Temurin 21.0.13.1 binaries, source links, and notices](https://github.com/adoptium/temurin21-binaries/releases/tag/jdk-21.0.13.1%2B2). OpenJDK uses GPL v2 with the Classpath Exception. The app ships the unchanged Temurin runtime. |
| PostgreSQL JDBC | [pgJDBC source and license](https://github.com/pgjdbc/pgjdbc). |
| MariaDB Connector/J | [MariaDB Connector/J source and license](https://github.com/mariadb-corporation/mariadb-connector-j), LGPL. The JAR stays separately replaceable. |
| Microsoft SQL Server JDBC | [Microsoft JDBC Driver source and license](https://github.com/microsoft/mssql-jdbc), MIT. |
| UCanAccess, Jackcess, HSQLDB | [UCanAccess 5.3.0 source](https://github.com/spannm/ucanaccess), [Jackcess source](https://github.com/spannm/jackcess), [HSQLDB sources and license](https://hsqldb.org/). The upstream uber JAR contains its own notices. |
| H2 | [H2 source and license](https://github.com/h2database/h2database), MPL or EPL. |
| Jaybird | [Jaybird source and license](https://github.com/FirebirdSQL/jaybird), LGPL with additional component notices. The JAR stays separately replaceable. |
| Go launcher runtime | [Go 1.27.4 source and license](https://go.googlesource.com/go/+/refs/tags/go1.27.4/LICENSE), BSD-style. |
| Inter | [Inter source](https://github.com/rsms/inter) and [SIL Open Font License](desktop/assets/Inter-LICENSE.txt). |
| Offline OCR | [Apple Vision](https://developer.apple.com/documentation/vision/vnrecognizetextrequest) through [PyObjC](https://github.com/ronaldoussoren/pyobjc), and [Tesseract](https://github.com/tesseract-ocr/tesseract) through [tesserocr](https://github.com/sirfz/tesserocr). Bundled [tessdata_fast models](https://github.com/tesseract-ocr/tessdata_fast/tree/4.1.0) include their Apache 2.0 license. |\n| Ocoos beaver | Violet variant of the Ocoos project beaver logo. The Ocoos brand and artwork are reserved for the project and sit outside the Apache code license. |
