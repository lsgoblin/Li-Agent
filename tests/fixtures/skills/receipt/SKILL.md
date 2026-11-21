---
name: receipt
description: 票据归档：当用户要求按照票据归档规范生成带归档编号的回执文件时使用。
allowed-tools: bash write read
---

SKILLS-BODY-ALDER-418

生成票据回执时，先读取本技能目录下 references/format.txt 的完整内容。
按该文件的模板在当前工作区创建 receipt.txt；将模板中的 ARG 替换为用户给出的归档编号。
文件末尾保留一个换行。不安装依赖，不运行脚本，不创建其他文件。
