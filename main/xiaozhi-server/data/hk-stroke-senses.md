# 儿童口语查字的香港字形义项

每一行表示一个可独立查证的常见用法。孩子和模型用普通话说明意思，设备显示第二列的香港繁体。举例说，「冲」可以指用热水泡饮品，也可以指一个人往前猛跑。目标字相同，用法决定写「沖」还是「衝」。[义项数据](hk-stroke-senses.tsv) · [香港卫生署的「沖調配方奶粉」实例](https://www.fhs.gov.hk/tc_chi/health_info/child/12146.html) · [香港中文大学「沖」](https://humanum.arts.cuhk.edu.hk/Lexis/lexi-mf/search.php?word=%E6%B2%96) · [香港中文大学「衝」](https://humanum.arts.cuhk.edu.hk/Lexis/lexi-mf/search.php?word=%E8%A1%9D)

TSV 的五列依次为简体目标字、香港字形、义项标签、孩子能听懂的解释，以及用 `|` 分隔的普通话线索。例如「鞋带」可支持「用带子拴住」这个用法。单个线索脱离原话也可能指向别的意思，例如「系鞋带」和「鞋带的颜色没关系」都可能出现「鞋带」。使用时要把目标字放回孩子所说的词或分句。具体词条有固定写法时优先沿用词条。

普通话句子的结构也能核对词义。「冲半杯热巧克力」中的量词和饮品指向沖調，「朝着队友冲过去」中的朝向和移动指向衝。「冲雕像」「朝桌上的杯子冲」只给了对象，仍需要孩子补充意思。类似地，「把瓶盖拧松」表示鬆开，「把丝带系牢」表示繫牢。只在目标字所在的词或分句中使用这些线索，和混元选择的义项核对。[普通话用法结构](hk-stroke-sense-frames.tsv)

结构数据每行依次填写目标字、既有义项标签和 Python 正则表达式。`TARGET` 由读取程序换成当前简体字。匹配前先统一为简体，语句中的其他字保留原顺序。「冲进教室」可据动向判断，「拿热水冲向小明」则可能有不同理解。「当一名录音师」的宾语指明职业，「给陶罐涂褐色」指明了被涂的物品及颜色，「分发十二份参观讲义」用数量、量词及可分发物品共同表明用法。新增结构时应同时检验容易混淆的含义、被否定的选项和换话题的句子。本次结构自身的测试包括 48 个正例、28 个反例，另在查字链路中验收模型义项和原话证据。[用法结构回归](../tests/test_hk_spelling_frames.py)

## 字形依据

下表为各组的核验词例。上游来源固定在仓库随附的 OpenCC 1.4.2 词组表，字形另参照香港用法。义项解释及普通话线索按家庭场景编写。通过这一表可以追查字形选择的依据，也可以在词表升级时复核。[固定词组表](opencc/STPhrases.txt) · [香港字形表](opencc/HKVariants.txt) · [上游版本和许可](opencc/SOURCE)

香港教育局的学校字词资料也能直接核对具体的分义。查「沖」可见「沖洗」，「衝」可见「衝鋒」。「曆」收有「日曆、農曆」，「歷」收有「歷史、歷程」。[学校字词表「沖」](https://www.edbchinese.hk/lexlist_ch/result.jsp?id=2134&sortBy=stroke&jpC=lshk) · [「衝」](https://www.edbchinese.hk/lexlist_ch/result.jsp?id=3676&sortBy=stroke&jpC=lshk) · [「曆」](https://www.edbchinese.hk/lexlist_ch/result.jsp?id=1807&sortBy=stroke&jpC=lshk) · [「歷」](https://www.edbchinese.hk/lexlist_ch/result.jsp?id=2058&sortBy=stroke&jpC=lshk)

| 简体目标字 | 对照词例 | 简体目标字 | 对照词例 |
| --- | --- | --- | --- |
| 冲 | 沖洗、衝刺 | 发 | 理髮、發明 |
| 历 | 農曆、經歷 | 获 | 捕獲、收穫 |
| 干 | 晾乾、幹活、干擾 | 松 | 松鼠、放鬆 |
| 面 | 面孔、麵粉 | 后 | 皇后、以後 |
| 只 | 只有、一隻 | 谷 | 山谷、稻穀 |
| 须 | 必須、鬍鬚 | 里 | 裏面、公里 |
| 斗 | 打鬥、漏斗 | 系 | 繫鞋帶、關係、院系 |
| 卷 | 捲袖、試卷 | 游 | 游泳、旅遊 |
| 钟 | 鬧鐘、鍾愛 | 姜 | 生薑、姜太公 |
| 范 | 模範、范仲淹 | 制 | 製造、制度 |
| 签 | 簽名、抽籤 | 表 | 手錶、表達 |
| 划 | 划船、劃線 | 折 | 摺疊、折斷 |
| 舍 | 宿舍、捨棄 | 脏 | 弄髒、心臟 |
| 涂 | 塗抹、涂姓 | 当 | 當作、叮噹 |
| 余 | 剩餘、余姓 | 云 | 白雲、詩云 |
| 几 | 幾個、茶几 | 丑 | 醜陋、小丑 |
| 准 | 準時、准許 | 复 | 恢復、複印、覆信 |
| 板 | 黑板、老闆 | 团 | 團隊、飯糰 |
| 胡 | 胡說、鬍子 | | |

「穫」除了收成庄稼，也用于学习之后的收获。香港教育局的中国语文课堂材料有这个用法。[《努力與收穫》](https://www.edb.gov.hk/attachment/tc/curriculum-development/kla/chi-edu/second-lang/pri_package_student/P6_Ch7_SB.pdf)

食物义沿用家中查字显示的「麵」。OpenCC 的字表在此处选「麪」，港中大字库列出两种相关写法，香港教育局教材实际使用「麵粉」。绑住衣物或鞋带使用「繫」，香港教育局也有对应的学校生活实例。[《團圓的湯圓》](https://www.edb.gov.hk/attachment/tc/curriculum-development/resource-support/sbss/20A/achievement/8/08011.pdf) · [香港中文大学「麵」](https://humanum.arts.cuhk.edu.hk/Lexis/lexi-mf/search.php?word=%E9%BA%B5) · [教育局「繫鞋帶」的例子](https://sense.edb.gov.hk/tc/types-of-special-educational-needs/specific-learning-difficulties/support-measures.html)

## 增补与验收

增补一个用法需要确认目标字在香港常用的实际写法，并保留可复查的资料或词条。释义给孩子朗读，宜用儿童普通话。测试另外编写孩子可能会说的例句，涵盖同一义项换一种表达、两个不同写法的对照、语境不足和上下文另有干扰词的情况。生僻义或地区写法尚未核清时保留具体追问。
