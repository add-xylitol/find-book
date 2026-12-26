// One bounded page image, in memory only. No file names or network clients.
#import <Foundation/Foundation.h>
#import <Vision/Vision.h>

int main(void) {
    @autoreleasepool {
        NSData *data = [[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
        if (!data.length || data.length > 12000000) return 1;
        VNRecognizeTextRequest *request = [VNRecognizeTextRequest new];
        request.recognitionLevel = VNRequestTextRecognitionLevelAccurate;
        request.recognitionLanguages = @[@"zh-Hans", @"zh-Hant", @"en-US"];
        request.usesLanguageCorrection = YES;
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithData:data options:@{}];
        NSError *error = nil;
        if (![handler performRequests:@[request] error:&error]) return 2;
        NSMutableString *text = [NSMutableString string];
        for (VNRecognizedTextObservation *line in request.results) {
            VNRecognizedText *match = [line topCandidates:1].firstObject;
            if (match && match.confidence >= 0.4) [text appendFormat:@"%@\n", match.string];
            if (text.length >= 6000) break;
        }
        [[NSFileHandle fileHandleWithStandardOutput] writeData:[text dataUsingEncoding:NSUTF8StringEncoding]];
    }
    return 0;
}
