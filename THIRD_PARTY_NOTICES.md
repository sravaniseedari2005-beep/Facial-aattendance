# Third-party notices

## @vladmandic/face-api and model assets

The browser face detection, landmarking and recognition library and model assets are from [vladmandic/face-api](https://github.com/vladmandic/face-api), version 1.7.15 for the npm package and upstream commit `189226d63aabb48cb40776fd1c453ebc0fa722f1` for the model files in `public/models/`.

The repository's MIT license applies:

> MIT License
>
> Copyright (c) Vladimir Mandic
>
> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the “Software”), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED “AS IS”, WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

The npm dependency tree is recorded in `package-lock.json`. The bundled model assets are served by this app, not loaded from the upstream project during use.
