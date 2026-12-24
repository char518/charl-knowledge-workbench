#import <Foundation/Foundation.h>
#import <Vision/Vision.h>
#import <AppKit/AppKit.h>

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc < 2) {
            fprintf(stderr, "usage: ocr <image>\n");
            return 2;
        }
        NSString *path = [NSString stringWithUTF8String:argv[1]];
        NSImage *image = [[NSImage alloc] initWithContentsOfFile:path];
        if (!image) {
            fprintf(stderr, "cannot load image: %s\n", argv[1]);
            return 3;
        }
        CGImageRef cg = [image CGImageForProposedRect:NULL context:nil hints:nil];
        VNRecognizeTextRequest *request = [[VNRecognizeTextRequest alloc] init];
        request.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
        request.recognitionLanguages = @[@"zh-Hans", @"en-US"];
        request.usesLanguageCorrection = YES;
        request.minimumTextHeight = 0.006;
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:cg options:@{}];
        NSError *error = nil;
        if (![handler performRequests:@[request] error:&error]) {
            fprintf(stderr, "ocr failed: %s\n", error.localizedDescription.UTF8String);
            return 4;
        }
        NSMutableArray *out = [NSMutableArray array];
        for (VNRecognizedTextObservation *obs in request.results) {
            VNRecognizedText *candidate = [[obs topCandidates:1] firstObject];
            if (!candidate) continue;
            CGRect bb = obs.boundingBox;
            [out addObject:@{
                @"text": candidate.string ?: @"",
                @"x": @(bb.origin.x), @"y": @(bb.origin.y),
                @"w": @(bb.size.width), @"h": @(bb.size.height),
                @"confidence": @(candidate.confidence)
            }];
        }
        NSData *data = [NSJSONSerialization dataWithJSONObject:out options:0 error:&error];
        fwrite(data.bytes, 1, data.length, stdout);
        printf("\n");
    }
    return 0;
}
