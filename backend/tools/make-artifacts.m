#import <Foundation/Foundation.h>
#import <AppKit/AppKit.h>

static NSColor *hex(NSString *s) {
    unsigned long long v = strtoull(s.UTF8String, NULL, 16);
    return [NSColor colorWithCalibratedRed:((v >> 16) & 0xff) / 255.0
                                     green:((v >> 8) & 0xff) / 255.0
                                      blue:(v & 0xff) / 255.0 alpha:1];
}

static void drawText(NSString *text, NSRect rect, NSFont *font, NSColor *color, CGFloat lineSpacing) {
    NSMutableParagraphStyle *p = [[NSMutableParagraphStyle alloc] init];
    p.lineSpacing = lineSpacing;
    NSDictionary *attrs = @{NSFontAttributeName: font, NSForegroundColorAttributeName: color, NSParagraphStyleAttributeName: p};
    [text drawInRect:rect withAttributes:attrs];
}

static void makeScannedNotice(NSString *path) {
    CGFloat w = 1240, h = 1754;
    NSImage *image = [[NSImage alloc] initWithSize:NSMakeSize(w, h)];
    [image lockFocus];
    NSColor *paper = [NSColor colorWithCalibratedRed:0.985 green:0.978 blue:0.962 alpha:1];
    [paper setFill];
    NSRectFill(NSMakeRect(0, 0, w, h));
    for (int i = 0; i < 26; i++) {
        [[NSColor colorWithCalibratedWhite:0.55 alpha:0.008 + i * 0.0008] setStroke];
        NSBezierPath *p = [NSBezierPath bezierPathWithRect:NSMakeRect(8 + i * 6, 8 + i * 6, w - 16 - i * 12, h - 16 - i * 12)];
        p.lineWidth = 1;
        [p stroke];
    }
    [[NSColor colorWithCalibratedWhite:0.2 alpha:0.05] setStroke];
    NSBezierPath *edge = [NSBezierPath bezierPathWithRect:NSMakeRect(30, 30, w - 60, h - 60)];
    edge.lineWidth = 3;
    [edge stroke];

    NSColor *ink = hex(@"2b2f36");
    drawText(@"云栖科技 · 行政与园区管理部", NSMakeRect(120, h - 200, 900, 44), [NSFont systemFontOfSize:25 weight:NSFontWeightMedium], ink, 0);
    drawText(@"访客接待与会议室使用规范", NSMakeRect(120, h - 310, 1000, 90), [NSFont systemFontOfSize:54 weight:NSFontWeightBold], ink, 0);
    drawText(@"文件编号：ADM-2026-014    版本：V2.1    生效日期：2026-03-01", NSMakeRect(120, h - 375, 1000, 44), [NSFont systemFontOfSize:21], hex(@"4a5059"), 0);

    NSString *body = @"一、访客预约\n所有访客须由接待人提前 1 个工作日在「行政服务台」提交预约，填写姓名、单位、\n事由与预计到访时段。未预约访客原则上不予放行，紧急情况须由部门负责人确认。\n\n二、前台登记与通行\n访客到达 A 座一层后，向前台出示有效证件并领取临时通行卡。通行卡仅限当日使\n用，离场时归还。访客须由接待人全程陪同，不得单独进入研发办公区与机房区域。\n\n三、会议室预订\n会议室通过「云栖空间」小程序预订，单次预订不超过 2 小时，超时需重新提交。\n容纳 12 人以上的会议室须提前 1 个工作日预订，并在会议开始前 10 分钟签到。\n连续两次预订未使用的账号，将暂停预订权限 7 天。\n\n四、会议室设备与卫生\n会议结束后请关闭投屏、擦净白板并将桌椅复位。餐饮须在指定茶歇区使用，严禁\n将汤水、气味较大的食物带入会议室。损坏设备请在 2 小时内报修。\n\n五、访客网络\n访客 Wi-Fi 由前台发放临时账号，有效期 8 小时，不得共享给非来访人员。涉及\n客户数据的演示须使用隔离网络，具体参照《信息安全与数据分级规范》。\n\n六、违规处理\n违反本规范的，首次予以提醒；造成设备损坏或信息泄露的，按公司相关制度追责。";
    drawText(body, NSMakeRect(120, 210, w - 240, h - 640), [NSFont systemFontOfSize:27], ink, 15);

    [[NSColor colorWithCalibratedRed:0.78 green:0.18 blue:0.16 alpha:0.72] setStroke];
    NSBezierPath *seal = [NSBezierPath bezierPathWithOvalInRect:NSMakeRect(w - 360, 120, 200, 200)];
    seal.lineWidth = 6;
    [seal stroke];
    drawText(@"行政与园区\n管理部", NSMakeRect(w - 355, 185, 190, 100), [NSFont systemFontOfSize:28 weight:NSFontWeightBold], [NSColor colorWithCalibratedRed:0.78 green:0.18 blue:0.16 alpha:0.8], 4);
    NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithFocusedViewRect:NSMakeRect(0, 0, w, h)];
    [image unlockFocus];
    NSData *png = [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
    [png writeToFile:path atomically:YES];
}

static void makePDF(NSString *path) {
    CGFloat w = 595, h = 842;
    CGRect mediaBox = CGRectMake(0, 0, w, h);
    CGContextRef ctx = CGPDFContextCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], &mediaBox, NULL);
    if (!ctx) return;
    NSColor *ink = [NSColor colorWithCalibratedRed:0.12 green:0.14 blue:0.18 alpha:1];
    NSColor *muted = [NSColor colorWithCalibratedRed:0.36 green:0.40 blue:0.46 alpha:1];
    (void)muted;

    void (^beginPage)(void) = ^{
        CGPDFContextBeginPage(ctx, NULL);
        NSGraphicsContext *gc = [NSGraphicsContext graphicsContextWithCGContext:ctx flipped:YES];
        [NSGraphicsContext saveGraphicsState];
        [NSGraphicsContext setCurrentContext:gc];
        NSAffineTransform *t = [NSAffineTransform transform];
        [t translateXBy:0 yBy:h];
        [t scaleXBy:1 yBy:-1];
        [t concat];
        [NSColor.whiteColor setFill];
        NSRectFill(NSMakeRect(0, 0, w, h));
    };
    void (^endPage)(void) = ^{
        [NSGraphicsContext restoreGraphicsState];
        CGPDFContextEndPage(ctx);
    };

    beginPage();
    drawText(@"云栖 AI 平台", NSMakeRect(56, 70, w - 112, 50), [NSFont systemFontOfSize:24], muted, 0);
    drawText(@"2026 年产品价格与折扣政策", NSMakeRect(56, 110, w - 112, 60), [NSFont systemFontOfSize:30 weight:NSFontWeightBold], ink, 0);
    drawText(@"版本 V4.0 · 销售运营部 · 2026-01-15 发布", NSMakeRect(56, 175, w - 112, 30), [NSFont systemFontOfSize:11], muted, 0);
    drawText(@"本政策适用于云栖智能知识库（QiRAG）与云栖 Agent 平台的标准版、专业版和企业版订阅。所有报价均以人民币计价，含 6% 增值税。", NSMakeRect(56, 215, w - 112, 70), [NSFont systemFontOfSize:12], ink, 5);
    drawText(@"一、标准订阅价格", NSMakeRect(56, 310, w - 112, 30), [NSFont systemFontOfSize:15 weight:NSFontWeightSemibold], ink, 0);
    drawText(@"| 版本 | 席位数 | 年费（元/年） | 知识库容量 |\n| 标准版 | 10 席 | 39,800 | 50 GB |\n| 专业版 | 50 席 | 158,000 | 500 GB |\n| 企业版 | 200 席 | 498,000 | 3 TB |", NSMakeRect(56, 350, w - 112, 220), [NSFont systemFontOfSize:12], ink, 8);
    endPage();

    beginPage();
    drawText(@"二、折扣与优惠政策", NSMakeRect(56, 70, w - 112, 40), [NSFont systemFontOfSize:17 weight:NSFontWeightSemibold], ink, 0);
    drawText(@"1. 三年期合同享受 85 折；五年期合同享受 75 折。\n2. 教育、医疗与非营利机构在标准报价基础上享受 9 折。\n3. 单笔合同金额超过 100 万元，可申请 88 折，需销售 VP 审批。\n4. 老客户续费按上一年度实际支付金额的 92 折执行。\n5. 渠道合作伙伴统一按 7 折结算，不得低于 65 折对外报价。", NSMakeRect(56, 125, w - 112, 300), [NSFont systemFontOfSize:12.5], ink, 9);
    drawText(@"三、实施与增值服务", NSMakeRect(56, 460, w - 112, 40), [NSFont systemFontOfSize:17 weight:NSFontWeightSemibold], ink, 0);
    drawText(@"标准实施服务费为 30,000 元/项目，包含 2 个知识库搭建与 1 次管理员培训。\n定制开发按 2,800 元/人天计费，最低 10 人天起。\n私有化部署许可费为订阅价的 1.8 倍，首年免运维服务费。", NSMakeRect(56, 510, w - 112, 180), [NSFont systemFontOfSize:12.5], ink, 9);
    endPage();

    CGPDFContextClose(ctx);
    CGContextRelease(ctx);
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc < 3) { fprintf(stderr, "usage: make-artifacts image|pdf <out>\n"); return 2; }
        NSString *kind = [NSString stringWithUTF8String:argv[1]];
        NSString *path = [NSString stringWithUTF8String:argv[2]];
        if ([kind isEqualToString:@"image"]) makeScannedNotice(path);
        else if ([kind isEqualToString:@"pdf"]) makePDF(path);
        else return 2;
    }
    return 0;
}
