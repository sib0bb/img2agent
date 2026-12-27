# Third-party material

img2agent itself is under the [MIT License](LICENSE). It includes the following work by others.

## Danbooru tag list

`engine/img2agent/data/danbooru.csv` comes from [a1111-sd-webui-tagcomplete](https://github.com/DominikDoom/a1111-sd-webui-tagcomplete) (`tags/danbooru.csv`). The tag names and usage counts were compiled from Danbooru.

> MIT License
>
> Copyright (c) 2022 Dominik Reh
>
> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## Inter

The font of the app. Copyright 2016 The Inter Project Authors ([rsms/inter](https://github.com/rsms/inter)), under the [SIL Open Font License 1.1](https://openfontlicense.org/open-font-license-official-text/).

## Lucide

The icons of the app. Copyright (c) 2026 Lucide Icons and Contributors ([lucide.dev](https://lucide.dev)), under the ISC License. Some of the icons come from Feather, Copyright (c) 2013-present Cole Bemis, under the MIT License.

## Everything else

The other packages are listed in `engine/requirements.txt` (Python) and `app/package.json` (Electron and JavaScript). After installing them, `python -m pip show <package>` and `npm view <package> license` print the license of each one.
