# 香港查字的字形判断依据

`policy.tsv` 覆盖本仓库固定版本 OpenCC 的 `STCharacters.txt` 中全部 276 个有两个或以上不同输出的单字。每行依次记录输入字、处理方式、可用的常用字形和依据。清单由开发者离线维护。孩子的查询只读本地文件。[OpenCC 版本、授权和六份原始词表](../opencc/SOURCE)

本次盘点有 4 个字的候选归为同一香港写法、17 个字有核实过的日常默认写法、220 个字保留按具体用法处理、35 个字仍待审定。对全部候选去重得到 574 个查询字，逐一查阅教育局字词表，422 个得到字头或转收记录。学校表中没有收录某个候选时，单凭这一点无法判定它是否另有用法。

| mode | 可使用的依据 | 日常查询 |
| --- | --- | --- |
| `converged` | 全部候选逐一经项目的香港字形转换后结果完全相同 | 采用唯一的香港字形 |
| `common` | 逐字核实香港小学字表采用的字头、候选之间的异体关系和日常用法。另核对古义、姓氏等容易混淆的情形 | 已确认孩子要查的字、又没有更具体的词条例外时，采用表中的日常字形 |
| `contextual` | 有能区分写法的词条。用法差异也可来自人名、古语和固定搭配 | 使用具体词条或经核实的义项。此行不指定缺省字形 |
| `unreviewed` | OpenCC 收录多个写法，现有证据不足以建立通用选择规则 | 仍可使用已经核实的具体词条。其余用法保留待查 |

**资料核对日期为 2026 年 11 月 28 日。** 香港教育局检索系统按汉字提供字头、异体标记及教学词例。清单中的 `EDB:2540` 等编号是检索系统的字头编号。可将下列「玩」页网址中的 `2540` 换为对应四位编号。编号后的括号记录多个查询字明确转收至同一字头的情况。查询不到另一候选只说明这次检索未命中，仍需要其他字书的正面证据才能设置常用字形。[《香港小學學習字詞表》](https://www.edbchinese.hk/lexlist_ch/index.jsp) · [「玩」字頭與教學詞例](https://www.edbchinese.hk/lexlist_ch/result.jsp?id=2540&sortBy=stroke&jpC=lshk)

`CUHK` 指香港中文大学《汉语多功能字库》，`MOE` 指台湾教育部《异体字字典》，编号为该字书的条目 ID。后者提供异体关系的旁证，香港课堂使用哪个常用字形，核对香港资料。下列条目可用于复查 `common` 的人工判定。

| 字 | 异体或日常用法的旁证 |
| --- | --- |
| 個、玩、拿、證 | [箇](https://humanum.arts.cuhk.edu.hk/Lexis/lexi-mf/search.php?word=箇) · [翫](https://humanum.arts.cuhk.edu.hk/Lexis/lexi-mf/search.php?word=翫) · [拿](https://humanum.arts.cuhk.edu.hk/Lexis/lexi-mf/search.php?word=拿) · [証](https://humanum.arts.cuhk.edu.hk/Lexis/lexi-mf/search.php?word=証) |
| 俊、壩、堤、掛 | [儁](https://dict.variants.moe.edu.tw/dictView.jsp?ID=1369) · [垻](https://dict.variants.moe.edu.tw/dictView.jsp?ID=8756) · [堤與隄](https://dict.variants.moe.edu.tw/dictView.jsp?ID=8162) · [挂](https://dict.variants.moe.edu.tw/dictView.jsp?ID=17448) |
| 果、澄、焰、狸 | [菓](https://dict.variants.moe.edu.tw/dictView.jsp?ID=20764) · [澂](https://dict.variants.moe.edu.tw/dictView.jsp?ID=24964) · [燄](https://dict.variants.moe.edu.tw/dictView.jsp?ID=25834) · [貍](https://dict.variants.moe.edu.tw/dictView.jsp?ID=27184) |
| 矩、繃 | [榘](https://dict.variants.moe.edu.tw/dictView.jsp?ID=30201) · [綳](https://dict.variants.moe.edu.tw/dictView.jsp?ID=-33799) |

`STPhrases` 后的“原词→字”记录实际词表对该字的选择。取证时要求原词中输入字只出现一次、所有输出与原词等长，且各输出在该位置经香港字形转换后相同。至少两种写法分别有词例，便有理由保留按词选择。这里的例子用于审计转换词表，遇到香港教育用法和更具体的词典解释时，需要单独核对。例如「拿云」有固定写法「拏雲」，普通的「拿书包」使用「拿」。`HKVariants` 可直接在同名香港转换表中复核。

### 音箱可以说的例词

`examples.tsv` 的三列依次为原字、可单独念出的普通话词语、该词中目标字的香港写法。本次列出 122 个字、247 个例词。每个收录的字至少有两个不同写法可供比较，最多列三种。例词经本地词表按字的位置核对，并尽量选取小学学习词表中能找到的日常用例。香港教学词表对同一词给出不同书写的例子暂缓采用。审核时还去除了难以用语音说明的冷僻姓氏和仅有古籍片段的对比。人名、地名和成语中的字只说明那个词自身的写法。

维护例词时，逐项检查输入词、目标字位置、香港输出及同组的另一种写法，再用孩子没有说过的句子测试。例词用途是让孩子用意义区分写法。例如「杯子」和「獎盃」可以供孩子比对，听到带“奖”或“杯”的另一个句子并不能单凭一个相同字确定写法。

日常查字以外，姓名、古籍原文和指定异体可能需核对原出处。升级 OpenCC 或香港学习资料时，重新比对候选集合、香港归一后的结果和原先保存的例词，同时检查多种写法在具体词里是否仍然需要区分。
