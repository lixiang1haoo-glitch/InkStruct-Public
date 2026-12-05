---
description: 用手写实验记录演示题名居中、署名靠右、显式分页和多框续排。
---

<script setup>
import { withBase } from 'vitepress'
</script>

# 用 Markdown 控制手写版面

把实验记录的题名放在纸面中间，姓名和日期排在右边，再把测量数据放到下一张纸。这一页用 **参考字体** 和 **普通页面** 演示。新建排版文档，选 **Markdown 混排**，从 **视图 → 并排** 对照左边的原文和右边的纸面。

## 题名居中，署名靠右 {#paragraph-align}

把下面整段粘贴到空文档。题名用普通的一行文字。开头和结尾指令各占一行，可直接照抄。

```markdown
\begin{paragraphalign}{center}
单摆实验记录
\end{paragraphalign}

实验目的

测量单摆的周期。

\begin{paragraphalign}{right}
记录人：王明\newline
日期：12 月 4 日
\end{paragraphalign}
```

完整纸面上，**单摆实验记录**在上方居中，**实验目的**和正文靠左，**记录人**和**日期**在右侧对齐。同一个窗口看不全时，把缩放调到 **75%**，或选 **视图 → 预览**，给纸面让出横向空间。

[![InkStruct 并排窗口显示完整 A5 纸面，纸张四边可见，题名居中、正文在左侧、署名和日期靠右](/screenshots/v0200/markdown-alignment.png)](/screenshots/v0200/markdown-alignment.png)

图中用 A5 纵向纸张，四边边距各 15 mm。对齐以**正文框**为准，四边留白不对称、或纸上有多个正文框时，居中位置随所在正文框而定。

已有段落可以把光标放进去，点源码上方的左对齐、居中或右对齐按钮。指令中的 `left`、`center`、`right` 对应这三种方式。区块作用于普通段落。想做大的章节标题，可以单独用 `# 实验目的`，字号从[标题设置](./settings#headings)调整。

## 换行还是另起一段

姓名和日期适合紧挨着写。把 `\newline` 放在第一行末尾，第二行紧接在下一源码行。若希望新内容另起一段并使用文档的段距和首行缩进，在两段之间留一行空白。日期跑到姓名同一行时，先检查 `\newline` 前的反斜杠。

## 让测量数据从下一页开始 {#breaks}

用下面的两页示例替换原文。让 `\newpage` 独占一行，前后各留一空行。

```markdown
# 实验准备

固定支架，量好摆长。

先做一次试测。

\newpage

# 测量记录

每次计时十个周期，记录两组结果。
```

第 1 页只写实验准备，下方即使还有空间也保持空白。第 2 页才从「测量记录」开始。可用预览上方的页码依次跳到 **第 1 / 2 页** 和 **第 2 / 2 页**。

<div class="paper-comparison">
  <figure>
    <a :href="withBase('/screenshots/v0200/markdown-page-before.png')"><img :src="withBase('/screenshots/v0200/markdown-page-before.png')" width="1282" height="1819" alt="完整第 1 页，只有实验准备，页面下方留白"></a>
    <figcaption>第 1 页 · 实验准备</figcaption>
  </figure>
  <figure>
    <a :href="withBase('/screenshots/v0200/markdown-page-after.png')"><img :src="withBase('/screenshots/v0200/markdown-page-after.png')" width="1282" height="1819" alt="完整第 2 页，测量记录从页顶开始"></a>
    <figcaption>第 2 页 · 测量记录</figcaption>
  </figure>
</div>

这两张图是同一份示例的实际成品。可点击放大。删掉指令再看一次，两节会同排在第一页。

## 跳到预印纸的下一栏 {#frame-break}

使用有多个正文框的模板时，让 `\framebreak` 独占一行，可提前结束当前栏。假如续页有三个按顺序编排的框，在上方大框的正文后加入 `\framebreak`，下一段就进入左下框。再加一次可进入右下框。同页没有下一个正文框时，才会继续到后续页面。要直接换纸用 `\newpage`。

应用[预印教案模板](./lesson-plan-template)后，按正文框的编号核对文字实际落到哪一栏。换页和换框都写在正文段落之间。

## 在笔记中插入公式和数据表 {#mixed-content}

如果前面选了 A5，先在 **设置 → 当前文档 → 页面设置** 将普通页面改为 **A4**，并点 **应用到当前文档**。纸面变宽后可沿用默认表格尺寸。

`$T$` 适合写在句子里。单独成行的计算式用两行 `$$` 围起来。整段复制可排出两次测量的结果。

```markdown
用 $t$ 表示十个周期的总时间。

$$
T=\frac{t}{10}
$$

| 次数 | 总时间 |
| --- | --- |
| 1 | 12.6 |
| 2 | 12.4 |
```

预览中，分式应出现在数据表上方，表格的首行为列名。打开[这份示例的完整成品](/screenshots/v0200/markdown-formula-table.png)可核对位置和列宽。如果要插入实验装置图或给线稿加物理量标注，接着做[表格与插图](./elements)。

## 把课题填进预印栏 {#named-fields}

有预印课题栏时，先应用带字段的模板，再点源码上方的 **填写字段…**。在「课题」填内容，点 **应用字段修改**，回预览确认文字落在印框里。正文仍从正文框开始排。可跟做[预印教案模板中的课题栏](./lesson-plan-template#fill-and-check)。
