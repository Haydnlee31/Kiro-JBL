import type { CheckIn } from "@kiro/contracts";

export const checkinChoices: {
  key: keyof Pick<CheckIn, "mood" | "sleep" | "appetite" | "pain" | "medication">;
  en: string;
  zh: string;
  opts: { v: string | number; en: string; zh: string }[];
}[] = [
  {
    key: "mood",
    en: "Mood",
    zh: "心情",
    opts: [
      { v: 1, en: "Very low", zh: "很差" },
      { v: 2, en: "Low", zh: "不太好" },
      { v: 3, en: "Okay", zh: "一般" },
      { v: 4, en: "Good", zh: "好" },
      { v: 5, en: "Very good", zh: "很好" },
    ],
  },
  {
    key: "sleep",
    en: "Sleep",
    zh: "睡眠",
    opts: [
      { v: "good", en: "Good", zh: "好" },
      { v: "ok", en: "Okay", zh: "一般" },
      { v: "poor", en: "Poor", zh: "不好" },
    ],
  },
  {
    key: "appetite",
    en: "Meals",
    zh: "饮食",
    opts: [
      { v: "normal", en: "Normal", zh: "正常" },
      { v: "reduced", en: "Less", zh: "吃得少" },
      { v: "poor", en: "Very little", zh: "几乎没吃" },
    ],
  },
  {
    key: "pain",
    en: "Pain",
    zh: "疼痛",
    opts: [
      { v: "none", en: "None", zh: "不痛" },
      { v: "mild", en: "A little", zh: "有点痛" },
      { v: "severe", en: "A lot", zh: "很痛" },
    ],
  },
  {
    key: "medication",
    en: "Medicine",
    zh: "吃药",
    opts: [
      { v: "taken", en: "Taken", zh: "已吃" },
      { v: "not_taken", en: "Not taken", zh: "没吃" },
      { v: "unsure", en: "Not sure", zh: "不确定" },
    ],
  },
];
