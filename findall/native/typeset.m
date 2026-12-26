// CoreText compositor for validated, UTF-8 text editions. No HTML, scripts or network.
#import <Foundation/Foundation.h>
#import <CoreText/CoreText.h>
#import <CoreGraphics/CoreGraphics.h>
#import <AppKit/AppKit.h>

static CGContextRef pdf;
static int page;
static CGFloat y;
static NSString *book;
static NSDictionary *style(NSString *face, CGFloat size, NSInteger rgb) {
    NSColor *ink=[NSColor colorWithSRGBRed:((rgb>>16)&255)/255.0 green:((rgb>>8)&255)/255.0 blue:(rgb&255)/255.0 alpha:1];
    NSFont *font=[NSFont fontWithName:face size:size] ?: [NSFont systemFontOfSize:size];
    return @{NSFontAttributeName:font,NSForegroundColorAttributeName:ink};
}
static void line(NSString *text, NSDictionary *attributes, CGFloat x, CGFloat baseline, CGFloat width, CGFloat alignment) {
    NSAttributedString *str=[[NSAttributedString alloc] initWithString:text attributes:attributes];
    CTLineRef l=CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)str);
    CGContextSetTextPosition(pdf,x+CTLineGetPenOffsetForFlush(l,alignment,width),baseline);
    CTLineDraw(l,pdf);
    CFRelease(l);
}
static void newPage(void){
    if(page)CGContextEndPage(pdf);
    CGContextBeginPage(pdf,NULL);
    page++;
    CGContextSetTextMatrix(pdf,CGAffineTransformIdentity);
    if(page>1){
        NSString *header=book.length>48?[[book substringToIndex:46] stringByAppendingString:@"…"]:book;
        line(header,style(@"PingFangSC-Regular",9,0x697388),46,675,412,0);
        line([NSString stringWithFormat:@"%d",page-1],style(@"Georgia",10,0x445577),46,28,412,.5);
        CGContextSetRGBStrokeColor(pdf,.78,.81,.85,1);
        CGContextSetLineWidth(pdf,.45);
        CGContextMoveToPoint(pdf,46,665);CGContextAddLineToPoint(pdf,458,665);CGContextStrokePath(pdf);
    }
    y=635;
}
static void paragraph(NSString *text, NSDictionary *attributes, CGFloat spacing, CGFloat after) {
    if (!text.length) return;
    NSAttributedString *str=[[NSAttributedString alloc] initWithString:text attributes:attributes];
    CTTypesetterRef ts=CTTypesetterCreateWithAttributedString((__bridge CFAttributedStringRef)str);
    for(CFIndex pos=0;pos<str.length;){
        if(y<57)newPage();
        CFIndex n=CTTypesetterSuggestLineBreak(ts,pos,412);
        if(n<=0)exit(5);
        CTLineRef l=CTTypesetterCreateLine(ts,CFRangeMake(pos,n));
        CGContextSetTextPosition(pdf,46,y);
        CTLineDraw(l,pdf);CFRelease(l);
        pos+=n;y-=spacing;
    }
    CFRelease(ts);
    y-=after;
}
int main(int argc,const char **argv){
    @autoreleasepool{
        if(argc!=3)return 1;
        NSData *data=[NSData dataWithContentsOfFile:@(argv[1])];
        NSDictionary *input=[NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
        book=input[@"title"];
        if(![input[@"chapters"] count]||!book.length)return 2;
        bool zh=[input[@"lang"] hasPrefix:@"zh"];
        CGRect box=CGRectMake(0,0,504,720);
        NSURL *dest=[NSURL fileURLWithPath:@(argv[2])];
        NSDictionary *meta=@{(id)kCGPDFContextTitle:book,(id)kCGPDFContextAuthor:input[@"author"],(id)kCGPDFContextCreator:@"找一切 · 阅读版"};
        pdf=CGPDFContextCreateWithURL((__bridge CFURLRef)dest,&box,(__bridge CFDictionaryRef)meta);
        if(!pdf)return 3;
        newPage();
        CGContextSetRGBFillColor(pdf,.08,.15,.32,1);
        CGContextFillRect(pdf,box);
        CGContextSetRGBFillColor(pdf,.97,.72,.33,1);
        CGContextFillRect(pdf,CGRectMake(46,605,45,4));
        line(@"找一切    /    文字阅读版",style(@"PingFangSC-Medium",13,0xf4ce84),46,628,410,0);
        y=481;
        paragraph(book,style(zh?@"SongtiSC-Bold":@"Georgia-Bold",34,0xffffff),46,14);
        paragraph(input[@"author"],style(@"PingFangSC-Regular",15,0xe0e9ff),24,0);
        line(input[@"ref"],style(@"Georgia",11,0xc5d4ff),46,54,410,0);
        NSDictionary *body=style(zh?@"SongtiSC-Regular":@"Georgia",zh?14.4:13.2,0x1b2639);
        NSDictionary *heading=style(zh?@"SongtiSC-Bold":@"Georgia-Bold",19,0x1b429a);
        for(NSDictionary *ch in input[@"chapters"]){
            @autoreleasepool {
                if(page==1 || y<152 || [ch[@"long"] boolValue])newPage();
                else y-=15;
                paragraph(ch[@"name"],heading,29,10);
                for(NSString *part in ch[@"body"]){
                    @autoreleasepool {paragraph(part,body,zh?24:21,8);}
                }
            }
        }
        CGContextEndPage(pdf);CGPDFContextClose(pdf);CGContextRelease(pdf);
        CGPDFDocumentRef doc=CGPDFDocumentCreateWithURL((__bridge CFURLRef)dest);
        if(!doc || CGPDFDocumentGetNumberOfPages(doc)!=page || page<2)return 4;
        CGPDFDocumentRelease(doc);
        printf("%d\n",page);return 0;
    }
}
