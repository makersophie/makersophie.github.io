## Documentation

### Problem

Our department's shared kitchen had a screen on the wall that nobody looked at, and the brief was to do something with it. Showing more information, like weather, menus, or events, would only make it one more screen to ignore.

### Insights

- **A kitchen is for waiting.** People wait for food, eat alone or together, and make awkward small talk. They don't need more data; they need a small reason to look up.
- **Flip a reaction.** A real mouse makes people shout "Ew!" or "Go away!" What if spotting one became the nicest moment of the day?
- **Quiet is the reward.** If the mice only come out when the room is calm, people lower their voices to see them, and share the moment.
- **Test the vibe before the build.** Playing Cat TV videos on the screen showed how a mouse should run, how people react, and that we needed a more powerful Raspberry Pi.

### Solution

The Kitchen Mice is a sound-reactive stop-motion piece. Mice come out of a tiny vintage-dollhouse wall when the room is quiet and scurry home when it gets loud. To make the mice less like mice and the screen less like a screen, we used cat toys and a handmade set, then shot every movement frame by frame for its vintage feel and smooth transitions. Pseudocode for five sequences (base, appear, loop, flee, plus an easter egg and a loading screen) kept the two of us and our AI coding tools working from one plan, and Python switches frames based on how loud the room is.

Installing it in a real kitchen added a physical reset button, a live sound dashboard to set the threshold on site, and an event log for debugging. The microphone only measures volume; nothing is recorded. The project led to a sequel, Bat Altar, and a talk on staying creative in the age of AI. You can play with the mice on this site's home page.

# 中文

### 問題

系上共用廚房的牆上有一台螢幕，卻沒有人在看，題目就是用它做點什麼。再多放天氣、菜單或活動資訊，只會讓它變成另一個被忽略的螢幕。

### 洞察

- **廚房是用來等待的地方。** 大家在這裡等食物、一個人或一群人吃飯、尷尬地閒聊。他們需要的不是更多資訊，而是一個抬頭的小理由。
- **翻轉一種反應。** 看到真的老鼠，大家會大叫「噁！」或「走開！」如果看到老鼠，反而成為今天最可愛的片刻呢？
- **安靜就是獎勵。** 如果老鼠只在房間安靜時出來，大家會壓低聲音等牠們，一起分享那個片刻。
- **先測氛圍，再動手做。** 在螢幕上播放給貓看的影片，讓我們知道老鼠該怎麼跑、人會怎麼反應，也發現需要效能更好的 Raspberry Pi。

### 解法

The Kitchen Mice 是一件會對聲音反應的定格動畫作品。房間安靜時，老鼠會從一面復古娃娃屋風格的小牆裡跑出來；一旦變吵，牠們就躲回家。為了讓老鼠不那麼像真的老鼠、螢幕不那麼像螢幕，我們用貓玩具和手作場景，一格一格拍下每個動作，保留復古質感，也讓段落之間轉換得更順。我們先寫好虛擬碼，規劃出五段動畫（待機、出現、停留、逃跑，加上彩蛋和讀取畫面），讓兩個人和 AI 寫程式工具都照同一份計畫工作；Python 依照房間音量切換畫面。

真正裝進廚房後，我們加了實體重置按鈕、可以在現場設定音量門檻的即時聲音面板，以及方便除錯的事件紀錄。麥克風只量測音量，不會錄下任何聲音。這件作品延伸出續作 Bat Altar，也成為一場「在 AI 時代保持創意」的演講。你可以在網站首頁和這群老鼠玩。
