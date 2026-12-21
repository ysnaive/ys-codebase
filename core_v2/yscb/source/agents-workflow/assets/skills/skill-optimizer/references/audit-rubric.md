# 技能五維度診斷量表 (Skill Audit Rubric)

1. **觸發精準度**：`description` 是否清楚區分被動攔截條件 vs. 顯式限定觸發，無過度寬泛搶詞。
2. **主體精簡度**：`SKILL.md` 主體是否維持精實，無把長篇附錄或範例直接塞在主檔耗盡注意力。
3. **漸進式揭露完整性**：所有 `./references/*.md` 是否於主體具顯式連結，零孤兒檔亦無死鏈。
4. **跨宿主可攜性**：是否以 `@{literal.begin}()@{locale}(...)@{literal.end}()`、`@{literal.begin}()@{skill}(...)@{literal.end}()` 與 `@{literal.begin}()@{path}(...)@{literal.end}()` 取代寫死的宿主名詞與本機路徑。
5. **語意單一真理**：是否與中央規範重複貼上相同段落（應改以 `@{literal.begin}()@{path}("standard://...")@{literal.end}()` 指向單一真理）。
