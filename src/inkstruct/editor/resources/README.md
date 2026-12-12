# Latin Modern Math

The public resource preparation step downloads the unmodified CTAN distribution of Latin Modern Math 1.959, dated 2014-09-05. The ZIP includes the upstream font, manifest, notices, GUST Font License and documentation. InkStruct reads only `lm-math/opentype/latinmodern-math.otf` for the settings reference preview and the Latin, Greek and digit samples in the symbol selector. Both fonts are registered only for the running application.

- Source: [CTAN Latin Modern Math](https://ctan.org/pkg/lm-math)
- License: [GUST Font License](https://ctan.org/license/gfl), under the conditions of the LaTeX Project Public License 1.3c or later
- Authors: Bogusław Jackowski, Piotr Strzelczyk and Piotr Pianowski
- Distribution SHA-256: `3d906317f27279af05eb095aa4db5e7f3f87312e69d672e8f8928b64adcd403c`

# STIX Two Math

The symbol selector uses the unmodified [STIX Two Math 2.12 (b168a)](https://github.com/google/fonts/tree/823468bd7825152bce2b8fd2cf740432ad2fce8d/ofl/stixtwomath) for U+03D0, the Greek beta symbol missing from Latin Modern Math. The accompanying [SIL Open Font License 1.1](STIX-OFL.txt) includes the original copyright notice. Both files are pinned in packaging/public-resources.lock.json. This fallback does not change the reference geometry used for formula calibration.
