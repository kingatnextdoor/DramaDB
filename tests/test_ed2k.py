# -*- coding: utf-8 -*-
"""ED2K 链接解析测试（移植自 hgdb 的用例思路，样本全部为合成数据）。

真实样本有版权问题，不放进仓库；文件名与 hash 均为虚构。
"""
import ed2k

H1 = 'A' * 32
H2 = 'B' * 32
H3 = '0123456789ABCDEF0123456789ABCDEF'


def link(name, size=90015171, digest=H1):
    return 'ed2k://|file|%s|%d|%s|/' % (name, size, digest)


# ------------------------------ 单行解析 ------------------------------

class TestParseLink:
    def test_basic_link(self):
        r = ed2k.parse_link_line(link('www.98T.la@某剧-01.mp4'))
        assert r['hash'] == H1
        assert r['size'] == 90015171
        assert r['name'] == 'www.98T.la@某剧-01.mp4'
        assert r['title'] == '某剧'
        assert r['episode'] == 1
        assert r['episode_label'] == '01'
        # url 用解析字段重建，hash 统一大写
        assert r['url'] == link('www.98T.la@某剧-01.mp4')

    def test_hash_uppercased(self):
        r = ed2k.parse_link_line(link('某剧-01.mp4', digest='abcdef' + '0' * 26))
        assert r['hash'] == 'ABCDEF' + '0' * 26

    def test_hash_must_be_32_hex(self):
        # ss.txt 真实出现过：hash 混入非十六进制字符（AC7BDS29...）
        bad = link('某剧-01.mp4', digest='AC7BDS29C35F1BC1C85AD8DA1A0D9068'[:32])
        assert ed2k.parse_link_line(bad) is None

    def test_aich_segment_and_missing_slash(self):
        line = 'ed2k://|file|某剧-01.mp4|100|%s|h=ABCDEFAICH|' % H1
        assert ed2k.parse_link_line(line)['hash'] == H1
        line2 = 'ed2k://|file|某剧-01.mp4|100|%s|' % H1  # 缺尾部 / 但保留 |
        assert ed2k.parse_link_line(line2)['hash'] == H1

    def test_watermark_prefix_stripped(self):
        assert ed2k.split_name('www.98T.la@某剧-01.mp4')[0] == '某剧'
        assert ed2k.split_name('bbs.example.com@某剧-01.mp4')[0] == '某剧'

    def test_chinese_at_not_treated_as_watermark(self):
        # 中文里的 @ 不是站名水印，不能误切
        assert ed2k.split_name('某@剧-01.mp4')[0] == '某@剧'

    def test_episode_tail_2digit_and_3digit(self):
        # ss.txt 真实形态：01 与 010 混用，都应解析成 int
        assert ed2k.split_name('某剧-01.mp4') == ('某剧', 1, '01')
        assert ed2k.split_name('某剧-010.mp4') == ('某剧', 10, '010')

    def test_episode_mid_with_subtitle(self):
        # ss.txt 真实形态：某剧-01-素素篇.mp4
        assert ed2k.split_name('某剧-01-素素篇.mp4') == ('某剧', 1, '01')

    def test_episode_range_collection(self):
        assert ed2k.split_name('某剧-01-10 合集.mp4') == ('某剧', 1, '01-10')

    def test_episode_cn_style(self):
        assert ed2k.split_name('某剧第3集.mp4') == ('某剧', 3, '第3集')
        assert ed2k.split_name('某剧 第12话.mp4') == ('某剧', 12, '第12话')

    def test_episode_ep_style(self):
        assert ed2k.split_name('某剧.EP03.mp4') == ('某剧', 3, '03')

    def test_no_episode(self):
        title, ep, label = ed2k.split_name('某剧场版.mp4')
        assert (title, ep, label) == ('某剧场版', None, '')

    def test_pure_numeric_name_not_split(self):
        # 纯数字文件名拆不出剧名，整名保留
        title, ep, _ = ed2k.split_name('01.mp4')
        assert ep is None and '01' in title


# ------------------------------ 整段解析 ------------------------------

class TestParseLinks:
    def test_counts_and_dedup(self):
        text = '\n'.join([
            '》》》 单集链接-更新到 2026.10.12 》》》',   # 忽略：标题行
            '',                                              # 忽略：空行
            link('www.98T.la@某剧-01.mp4', digest=H1),
            link('www.98T.la@某剧-02.mp4', digest=H2),
            link('www.98T.la@某剧-01.mp4', digest=H1),      # 文件内重复
            'ed2k://|file|坏行.mp4|100|ZZZ|/',               # 无效
        ])
        r = ed2k.parse_links(text)
        assert len(r['links']) == 2
        assert r['lines'] == 5      # 空行不计入
        assert r['ignored'] == 1    # 只有标题行算忽略
        assert r['repeated'] == 1
        assert r['invalid'] == 1

    def test_empty_text(self):
        assert ed2k.parse_links('')['links'] == []


# ------------------------------ 编码探测 ------------------------------

class TestDecode:
    def test_utf8(self):
        data = '某剧-01.mp4'.encode('utf-8')
        text, enc = ed2k.decode_bytes(data)
        assert enc == 'utf-8' and '某剧' in text

    def test_utf8_bom(self):
        text, enc = ed2k.decode_bytes('某剧'.encode('utf-8-sig'))
        assert enc == 'utf-8' and text.startswith('某剧')

    def test_gbk(self):
        text, enc = ed2k.decode_bytes('某剧-01.mp4'.encode('gbk'))
        assert enc == 'gb18030' and '某剧' in text


# ------------------------------ 剧名归一化 ------------------------------

class TestNormalize:
    def test_brackets_and_notes(self):
        assert ed2k.normalize_title('《某剧》(2026)【完整版】') == '某剧'

    def test_season_and_suffix(self):
        assert ed2k.normalize_title('某剧 第二季') == '某剧'
        assert ed2k.normalize_title('某剧2 第二季') == '某剧'
        assert ed2k.normalize_title('某剧短剧全集') == '某剧'

    def test_keywords_degrade(self):
        ks = ed2k.title_keywords('《某剧》(2026)')
        # 从严格到宽松：完整剧名 -> 去括号备注 -> 片段
        assert ks[0] == ('某剧(2026)', '完整剧名') or '某剧' in ks[0]
        labels = [lab for _, lab in ks]
        assert labels[0] == '完整剧名'
        assert any(lab == '去掉季数/后缀' for lab in labels)

    def test_compound_title(self):
        whole, parts = ed2k.title_compounds('B中爱情故事.高三爱情故事')
        assert whole == 'B中爱情故事.高三爱情故事'
        assert parts == ['B中爱情故事', '高三爱情故事']

    def test_compound_single(self):
        _, parts = ed2k.title_compounds('普通剧名')
        assert parts == []


# ------------------------------ 分组 ------------------------------

def test_group_titles():
    links = [
        ed2k.parse_link_line(link('www.98T.la@甲剧-01.mp4', digest=H1)),
        ed2k.parse_link_line(link('www.98T.la@甲剧-02.mp4', digest=H2)),
        ed2k.parse_link_line(link('www.98T.la@乙剧-01.mp4', digest=H3)),
    ]
    groups = ed2k.group_titles(links)
    assert [t for t, _ in groups] == ['甲剧', '乙剧']
    assert len(groups[0][1]) == 2
