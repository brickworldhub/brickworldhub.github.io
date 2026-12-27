"""BrickDAW: PDF score of the tracks you choose (melody staves + chord names). No libraries needed, only Python.

Music symbols: outlines from Bravura, (c) Steinberg Media Technologies GmbH, SIL Open Font License 1.1 (LICENSE_Bravura_OFL.txt).
"""
try:
    import zlib
except ImportError:
    zlib = None

GLYPHS = {                                     # name: (outline in 1/250 of a staff space, box)
    "treble": (
        "376 415 m 374 427 376 428 382 434 c 398 449 419 470 438 491 c 522 583 572 702 572 815 c 572 902 548 988 507 1048 c "
        "492 1070 466 1098 455 1098 c 441 1098 410 1072 390 1050 c 316 968 292 843 292 739 c 292 681 299 616 306 575 c 308 "
        "563 309 561 297 551 c 233 498 164 437 112 373 c 43 287 0 194 0 87 c 0 -87 119 -252 364 -252 c 387 -252 413 -250 433 "
        "-246 c 444 -244 446 -243 448 -255 c 460 -322 475 -409 475 -456 c 475 -604 375 -622 316 -622 c 262 -622 236 -606 236 "
        "-593 c 236 -586 245 -583 268 -576 c 299 -567 335 -540 335 -482 c 335 -427 300 -380 239 -380 c 172 -380 132 -433 132 "
        "-495 c 132 -560 171 -658 322 -658 c 389 -658 519 -628 519 -458 c 519 -401 501 -306 490 -244 c 488 -232 489 -233 503 "
        "-227 c 604 -187 671 -102 671 11 c 671 139 577 252 430 252 c 404 252 404 252 401 270 c h 470 943 m 503 943 530 916 "
        "530 861 c 530 792 497 728 419 650 c 403 634 379 611 356 591 c 349 585 345 586 343 599 c 339 625 337 659 337 691 c "
        "337 847 409 943 470 943 c h 361 262 m 364 243 364 244 346 238 c 258 208 201 129 201 44 c 201 -46 248 -110 316 -133 "
        "c 324 -136 336 -139 343 -139 c 351 -139 355 -134 355 -128 c 355 -121 347 -118 340 -115 c 298 -97 268 -54 268 -8 c "
        "268 49 307 92 368 109 c 384 113 386 112 388 101 c 438 -197 l 440 -208 439 -208 424 -211 c 408 -214 388 -216 368 "
        "-216 c 193 -216 80 -119 80 20 c 80 79 90 158 173 252 c 233 319 279 356 326 394 c 336 402 338 401 340 390 c h 430 "
        "103 m 428 115 429 118 441 117 c 522 110 589 42 589 -46 c 589 -109 551 -160 495 -188 c 483 -194 481 -194 479 -182 c "
        "h f", [-2, -660, 673, 1100]),
    "bass": (
        "252 262 m 78 262 0 135 0 39 c 0 -41 42 -110 123 -110 c 186 -110 229 -66 229 -4 c 229 60 182 100 133 100 c 106 100 "
        "96 93 83 93 c 70 93 67 101 67 111 c 67 151 127 224 229 224 c 335 224 381 120 381 -37 c 381 -140 359 -260 297 -356 c "
        "237 -449 134 -534 10 -605 c 1 -610 -5 -615 -5 -623 c -5 -629 -1 -635 8 -635 c 13 -635 19 -633 25 -630 c 158 -565 "
        "286 -489 392 -375 c 479 -281 531 -159 531 -28 c 531 146 425 262 252 262 c h 629 180 m 598 180 574 156 574 125 c 574 "
        "94 598 70 629 70 c 660 70 684 94 684 125 c 684 156 660 180 629 180 c h 630 -71 m 599 -71 576 -94 576 -125 c 576 "
        "-156 599 -179 630 -179 c 661 -179 684 -156 684 -125 c 684 -94 661 -71 630 -71 c h f", [-7, -637, 686, 264]),
    "treble8": (
        "376 415 m 374 427 376 428 382 434 c 398 449 419 470 438 491 c 522 583 572 702 572 815 c 572 902 548 988 507 1048 c "
        "499 1060 487 1074 476 1084 c 516 1090 548 1115 548 1154 c 548 1173 544 1186 532 1198 c 525 1206 523 1209 535 1215 c "
        "562 1229 572 1249 572 1268 c 572 1296 552 1320 503 1320 c 452 1320 417 1295 417 1252 c 417 1238 421 1225 429 1216 c "
        "434 1209 436 1206 424 1201 c 392 1188 379 1166 379 1142 c 379 1115 394 1093 429 1085 c 416 1076 401 1062 390 1050 c "
        "316 968 292 843 292 739 c 292 681 299 616 306 575 c 308 563 309 561 297 551 c 233 498 164 437 112 373 c 43 287 0 "
        "194 0 87 c 0 -87 119 -252 364 -252 c 387 -252 413 -250 433 -246 c 444 -244 446 -243 448 -255 c 460 -322 475 -409 "
        "475 -456 c 475 -604 375 -622 316 -622 c 262 -622 236 -606 236 -593 c 236 -586 245 -583 268 -576 c 299 -567 335 -540 "
        "335 -482 c 335 -427 300 -380 239 -380 c 172 -380 132 -433 132 -495 c 132 -560 171 -658 322 -658 c 389 -658 519 -628 "
        "519 -458 c 519 -401 501 -306 490 -244 c 488 -232 489 -233 503 -227 c 604 -187 671 -102 671 11 c 671 139 577 252 430 "
        "252 c 404 252 404 252 401 270 c h 502 1305 m 526 1305 534 1289 534 1272 c 534 1256 527 1238 510 1227 c 506 1224 503 "
        "1223 495 1229 c 472 1246 464 1255 464 1270 c 464 1292 480 1305 502 1305 c h 453 1098 m 427 1100 418 1120 418 1137 c "
        "418 1152 425 1175 446 1188 c 451 1191 454 1191 461 1185 c 493 1160 501 1153 501 1138 c 501 1113 482 1098 458 1098 c "
        "h 470 943 m 503 943 530 916 530 861 c 530 792 497 728 419 650 c 403 634 379 611 356 591 c 349 585 345 586 343 599 c "
        "339 625 337 659 337 691 c 337 847 409 943 470 943 c h 361 262 m 364 243 364 244 346 238 c 258 208 201 129 201 44 c "
        "201 -46 248 -110 316 -133 c 324 -136 336 -139 343 -139 c 351 -139 355 -134 355 -128 c 355 -121 347 -118 340 -115 c "
        "298 -97 268 -54 268 -8 c 268 49 307 92 368 109 c 384 113 386 112 388 101 c 438 -197 l 440 -208 439 -208 424 -211 c "
        "408 -214 388 -216 368 -216 c 193 -216 80 -119 80 20 c 80 79 90 158 173 252 c 233 319 279 356 326 394 c 336 402 338 "
        "401 340 390 c h 430 103 m 428 115 429 118 441 117 c 522 110 589 42 589 -46 c 589 -109 551 -160 495 -188 c 483 -194 "
        "481 -194 479 -182 c h f", [-2, -660, 673, 1322]),
    "bass8": (
        "271 -507 m 255 -507 241 -509 229 -514 c 287 -474 342 -429 392 -375 c 479 -281 531 -159 531 -28 c 531 146 425 262 "
        "252 262 c 78 262 0 135 0 39 c 0 -41 42 -110 123 -110 c 186 -110 229 -66 229 -4 c 229 60 182 100 133 100 c 106 100 "
        "96 93 83 93 c 70 93 67 101 67 111 c 67 151 127 224 229 224 c 335 224 381 120 381 -37 c 381 -140 359 -260 297 -356 c "
        "237 -449 134 -534 10 -605 c 1 -610 -5 -615 -5 -623 c -5 -629 -1 -635 8 -635 c 13 -635 19 -633 25 -630 c 85 -601 143 "
        "-569 200 -533 c 190 -544 185 -558 185 -575 c 185 -589 189 -602 197 -611 c 202 -618 204 -621 192 -626 c 160 -639 147 "
        "-661 147 -685 c 147 -718 171 -744 225 -744 c 274 -744 316 -718 316 -673 c 316 -654 312 -641 300 -629 c 293 -621 291 "
        "-618 303 -612 c 330 -598 340 -578 340 -559 c 340 -531 320 -507 271 -507 c h 629 180 m 598 180 574 156 574 125 c 574 "
        "94 598 70 629 70 c 660 70 684 94 684 125 c 684 156 660 180 629 180 c h 630 -71 m 599 -71 576 -94 576 -125 c 576 "
        "-156 599 -179 630 -179 c 661 -179 684 -156 684 -125 c 684 -94 661 -71 630 -71 c h 270 -522 m 294 -522 302 -538 302 "
        "-555 c 302 -571 295 -589 278 -600 c 274 -603 271 -604 263 -598 c 240 -581 232 -572 232 -557 c 232 -535 248 -522 270 "
        "-522 c h 214 -639 m 219 -636 222 -636 229 -642 c 261 -667 269 -674 269 -689 c 269 -714 250 -729 226 -729 c 196 -729 "
        "186 -708 186 -690 c 186 -675 193 -652 214 -639 c h f", [-7, -746, 686, 264]),
    "black": (
        "97 -125 m 186 -125 295 -43 295 42 c 295 93 255 125 198 125 c 88 125 0 44 0 -42 c 0 -94 43 -125 97 -125 c h f", [-2, -127, 297, 127]),
    "half": (
        "97 -125 m 262 -125 295 9 295 42 c 295 93 254 125 196 125 c 47 125 0 10 0 -42 c 0 -95 42 -125 97 -125 c h 173 -46 m "
        "128 -76 97 -87 75 -87 c 54 -87 42 -76 35 -64 c 32 -58 29 -51 29 -44 c 29 -22 51 5 120 45 c 170 74 201 84 221 84 c "
        "240 84 251 75 258 63 c 261 57 264 51 264 44 c 264 24 243 0 173 -46 c h f", [-2, -127, 297, 127]),
    "whole": (
        "216 125 m 83 125 0 70 0 2 c 0 -65 57 -125 206 -125 c 370 -125 422 -68 422 2 c 422 73 309 125 216 125 c h 111 63 m "
        "122 98 159 103 190 103 c 259 103 314 29 314 -31 c 314 -38 313 -44 312 -50 c 307 -75 293 -92 268 -98 c 258 -101 247 "
        "-102 237 -102 c 228 -102 220 -101 211 -98 c 194 -93 178 -84 164 -72 c 156 -65 149 -58 143 -50 c 123 -27 108 7 108 "
        "39 c 108 47 109 55 111 63 c h f", [-2, -127, 424, 127]),
    "slash": (
        "0 -251 m 365 164 l 365 249 l 0 -166 l h f", [-2, -253, 367, 251]),
    "r1": (
        "282 -109 m 282 -17 l 282 -2 270 9 256 9 c 26 9 l 11 9 0 -2 0 -17 c 0 -109 l 0 -123 11 -135 26 -135 c 256 -135 l 270 "
        "-135 282 -123 282 -109 c h f", [-2, -137, 284, 11]),
    "r2": (
        "282 24 m 282 116 l 282 131 270 142 256 142 c 26 142 l 11 142 0 131 0 116 c 0 24 l 0 10 11 -2 26 -2 c 256 -2 l 270 "
        "-2 282 10 282 24 c h f", [-2, -4, 284, 144]),
    "r4": (
        "78 -38 m 94 -58 108 -77 121 -98 c 123 -102 127 -110 127 -112 c 127 -113 127 -115 126 -116 c 124 -120 120 -121 115 "
        "-121 c 111 -121 103 -119 99 -118 c 94 -118 88 -115 83 -115 c 40 -115 1 -158 1 -211 c 1 -261 44 -310 117 -366 c 125 "
        "-372 135 -375 143 -375 c 150 -375 157 -373 158 -369 c 159 -366 160 -364 160 -362 c 160 -353 152 -345 144 -338 c 131 "
        "-338 120 -311 118 -302 c 115 -294 114 -285 114 -276 c 114 -245 129 -210 161 -204 c 166 -203 171 -203 177 -203 c 206 "
        "-203 239 -214 255 -220 c 256 -220 257 -221 258 -221 c 261 -222 263 -222 265 -222 c 268 -222 270 -221 270 -218 c 270 "
        "-206 244 -173 233 -161 c 195 -115 164 -78 164 -22 c 164 -18 165 -13 165 -9 c 169 49 205 97 231 138 c 234 143 235 "
        "148 235 153 c 235 163 231 172 231 172 c 231 172 83 348 66 365 c 61 370 54 373 48 373 c 38 373 28 366 28 352 c 28 "
        "347 29 342 32 336 c 36 325 93 274 93 202 c 93 165 78 122 33 75 c 23 65 19 54 19 46 c 19 32 29 22 29 22 c h f", [-1, -377, 272, 375]),
    "r8": (
        "134 107 m 134 144 104 174 67 174 c 30 174 0 144 0 107 c 0 86 12 68 27 56 c 36 50 45 45 55 43 c 63 41 72 39 81 39 c "
        "95 39 109 42 120 46 c 134 50 143 54 156 61 c 158 62 160 62 161 62 c 165 62 166 58 166 53 c 166 50 166 46 165 42 c "
        "162 27 90 -172 72 -238 c 72 -250 95 -251 101 -251 c 112 -251 126 -249 136 -241 c 139 -239 237 112 237 112 c 241 130 "
        "246 146 247 151 c 247 161 237 166 235 167 c 233 167 230 167 224 163 c 217 157 167 97 134 97 c h f", [-2, -253, 249, 176]),
    "r16": (
        "208 111 m 208 149 178 179 140 179 c 103 179 72 149 72 111 c 72 91 84 72 100 60 c 108 54 118 49 128 46 c 135 44 143 "
        "43 152 43 c 166 43 182 46 194 50 c 208 54 217 58 230 65 c 233 66 235 67 237 67 c 240 67 242 65 242 60 c 242 57 241 "
        "52 239 45 c 237 37 193 -101 184 -120 c 176 -139 149 -151 135 -151 c 136 -147 136 -144 136 -141 c 136 -103 105 -73 "
        "68 -73 c 30 -73 0 -103 0 -141 c 0 -161 12 -180 28 -192 c 36 -198 45 -203 55 -206 c 63 -208 71 -209 80 -209 c 94 "
        "-209 110 -206 122 -202 c 136 -198 142 -195 155 -188 c 157 -188 159 -190 159 -193 c 159 -194 158 -195 158 -196 c 63 "
        "-479 l 63 -480 62 -481 62 -482 c 62 -490 71 -500 93 -500 c 122 -500 127 -488 131 -477 c 247 -96 l 273 -11 292 56 "
        "292 56 c 292 56 317 144 319 157 c 319 159 320 160 320 161 c 320 167 312 171 310 172 c 305 172 302 170 299 168 c 292 "
        "162 242 102 208 101 c h f", [-2, -502, 322, 181]),
    "f8u": (
        "238 -790 m 238 -790 264 -695 264 -617 c 264 -492 212 -374 149 -274 c 98 -195 56 -109 40 -13 c 37 3 29 9 19 9 c 8 9 "
        "0 6 0 -6 c 0 -245 l 66 -257 161 -393 197 -478 c 212 -512 221 -569 221 -628 c 221 -673 214 -720 197 -765 c 195 -771 "
        "194 -776 194 -780 c 194 -796 204 -805 210 -809 c 211 -810 213 -810 215 -810 c 222 -810 234 -804 238 -790 c h f", [-2, -812, 266, 11]),
    "f8d": (
        "240 760 m 254 718 261 668 261 623 c 261 564 236 480 221 446 c 184 362 134 281 0 236 c 0 1 l 0 -9 8 -14 16 -14 c 25 "
        "-14 38 -8 40 8 c 57 103 131 190 182 269 c 245 368 306 487 306 612 c 306 690 286 761 278 793 c 275 804 269 808 262 "
        "808 c 250 808 237 796 237 777 c 237 772 238 766 240 760 c h f", [-2, -16, 308, 810]),
    "f16u": (
        "272 -796 m 276 -791 279 -734 279 -686 c 279 -664 l 279 -622 268 -581 250 -544 c 250 -541 249 -539 249 -535 c 249 "
        "-533 249 -531 250 -528 c 253 -522 275 -462 275 -401 c 275 -388 274 -377 272 -365 c 262 -297 236 -269 164 -191 c 110 "
        "-133 54 -117 37 -11 c 35 0 23 2 17 2 c 11 2 0 -1 0 -8 c 0 -396 l 5 -396 l 67 -398 138 -400 207 -540 c 230 -588 239 "
        "-637 239 -689 c 239 -718 236 -748 231 -778 c 230 -782 230 -784 230 -787 c 230 -801 237 -809 244 -811 c 247 -812 249 "
        "-813 252 -813 c 259 -813 266 -809 272 -796 c h 209 -459 m 193 -434 176 -414 155 -390 c 108 -336 62 -312 41 -230 c "
        "40 -229 40 -228 40 -227 c 40 -223 46 -217 54 -217 c 62 -217 l 123 -217 177 -273 210 -322 c 228 -348 237 -379 237 "
        "-411 c 237 -418 237 -424 236 -431 c 234 -439 234 -449 229 -457 c 228 -460 221 -463 216 -463 c 213 -463 211 -462 209 "
        "-459 c h f", [-2, -815, 281, 4]),
    "f16d": (
        "240 786 m 246 754 249 720 249 687 c 249 634 240 581 217 533 c 148 393 67 390 5 388 c 0 388 l 0 1 l 0 -4 7 -9 17 -9 "
        "c 24 -9 35 -7 37 4 c 61 158 258 201 282 358 c 284 369 285 381 285 394 c 285 455 263 515 260 521 c 259 523 259 525 "
        "259 528 c 259 532 260 534 260 537 c 282 583 291 637 291 691 c 291 725 287 759 281 790 c 276 813 269 812 257 812 c "
        "245 811 237 803 240 786 c h 226 456 m 231 456 238 453 239 449 c 244 442 244 432 246 424 c 247 417 247 410 247 404 c "
        "247 371 238 341 220 315 c 187 266 123 210 62 210 c 54 210 l 46 210 40 215 40 220 c 40 221 40 222 41 223 c 62 305 "
        "118 328 165 383 c 186 406 203 426 219 452 c 221 455 223 456 226 456 c h f", [-2, -11, 293, 814]),
    "sharp": (
        "237 118 m 244 121 249 129 249 135 c 249 206 l 249 211 246 214 242 214 c 240 214 239 214 237 213 c 237 213 217 205 "
        "212 204 c 205 204 198 209 198 217 c 198 339 l 198 345 192 350 184 350 c 174 350 168 345 168 339 c 168 209 l 167 199 "
        "164 186 155 180 c 143 173 109 159 92 155 c 83 155 80 167 80 175 c 80 295 l 80 301 73 306 66 306 c 56 306 50 301 50 "
        "295 c 50 160 l 50 146 44 136 38 133 c 32 130 12 122 12 122 c 5 120 0 112 0 106 c 0 35 l 0 29 3 26 8 26 c 9 26 11 27 "
        "12 27 c 12 27 27 33 34 37 c 35 37 36 38 37 38 c 44 38 50 28 50 20 c 50 -79 l 50 -90 45 -99 39 -102 c 33 -104 12 "
        "-113 12 -113 c 5 -115 0 -123 0 -129 c 0 -200 l 0 -206 3 -209 8 -209 c 9 -209 11 -208 12 -208 c 12 -208 26 -202 35 "
        "-199 c 36 -198 37 -198 38 -198 c 45 -198 50 -209 50 -214 c 50 -337 l 50 -343 56 -348 63 -348 c 73 -348 80 -343 80 "
        "-337 c 80 -198 l 80 -185 85 -178 90 -176 c 151 -151 l 152 -151 154 -150 155 -150 c 163 -150 168 -162 168 -168 c 168 "
        "-293 l 168 -299 174 -304 181 -304 c 192 -304 198 -299 198 -293 c 198 -151 l 198 -143 202 -131 209 -128 c 216 -125 "
        "237 -117 237 -117 c 244 -114 249 -106 249 -100 c 249 -29 l 249 -24 246 -21 242 -21 c 240 -21 239 -21 237 -22 c 211 "
        "-32 l 205 -32 198 -26 198 -14 c 198 79 l 198 86 203 105 211 108 c h 168 -45 m 162 -65 115 -85 92 -85 c 86 -85 81 "
        "-83 80 -80 c 78 -76 77 -54 77 -30 c 77 1 78 36 80 44 c 82 61 128 82 153 82 c 160 82 166 80 168 76 c 170 71 172 46 "
        "172 19 c 172 -8 170 -36 168 -45 c h f", [-2, -350, 251, 352]),
    "flat": (
        "12 -170 m 15 -174 18 -175 21 -175 c 24 -175 27 -173 27 -173 c 57 -156 81 -129 106 -112 c 195 -50 226 11 226 57 c "
        "226 114 182 150 136 153 c 129 153 122 152 115 150 c 104 147 92 143 81 136 c 75 131 64 122 59 122 c 57 122 56 122 54 "
        "123 c 47 126 43 133 43 140 c 44 162 50 402 50 422 c 50 433 41 439 31 439 c 17 439 1 429 0 411 c 0 411 4 -160 12 "
        "-170 c h 47 -81 m 47 -81 44 -21 44 19 c 44 35 45 47 46 51 c 50 63 76 85 90 93 c 99 98 108 100 116 100 c 126 100 135 "
        "96 141 89 c 151 78 157 61 157 42 c 157 24 152 3 140 -18 c 127 -42 98 -74 68 -93 c 64 -95 61 -96 58 -96 c 49 -96 47 "
        "-86 47 -81 c h f", [-2, -177, 228, 441]),
    "nat": (
        "141 181 m 139 181 138 180 137 180 c 137 180 73 157 47 157 c 41 157 37 158 37 162 c 37 329 l 37 336 31 341 25 341 c "
        "12 341 l 5 341 0 336 0 329 c 0 -186 l 0 -192 3 -195 8 -195 c 9 -195 11 -194 12 -194 c 12 -194 14 -194 15 -193 c 29 "
        "-187 85 -163 114 -163 c 124 -163 131 -166 131 -174 c 131 -323 l 131 -330 136 -335 143 -335 c 156 -335 l 162 -335 "
        "168 -330 168 -323 c 168 179 l 168 184 164 187 160 187 c 159 187 157 187 156 186 c h 37 39 m 37 53 98 79 122 79 c "
        "128 79 131 78 131 74 c 131 -29 l 131 -47 74 -70 49 -70 c 42 -70 37 -68 37 -64 c h f", [-2, -337, 170, 343]),
    "dsharp": (
        "190 -32 m 179 -26 143 -6 143 1 c 143 15 176 30 190 35 c 194 35 198 34 202 34 c 218 34 233 38 240 44 c 245 49 247 64 "
        "247 80 c 247 97 244 115 240 120 c 236 125 220 127 203 127 c 185 127 167 125 162 120 c 158 117 157 99 157 81 c 152 "
        "70 136 34 124 34 c 110 34 94 67 90 81 c 90 98 87 116 82 120 c 78 125 62 127 46 127 c 29 127 11 125 5 120 c 2 118 0 "
        "101 0 83 c 0 65 2 47 5 44 c 12 38 30 34 47 34 c 51 34 54 35 57 35 c 68 29 104 9 104 2 c 104 -11 72 -27 58 -32 c 48 "
        "-32 l 30 -32 11 -34 5 -39 c 2 -42 0 -59 0 -77 c 0 -95 2 -113 5 -115 c 12 -121 28 -125 45 -125 c 60 -125 76 -122 82 "
        "-115 c 88 -110 90 -93 90 -77 c 90 -76 91 -74 92 -73 c 98 -59 110 -31 123 -31 c 136 -31 153 -63 157 -77 c 157 -95 "
        "158 -112 162 -115 c 169 -121 185 -125 202 -125 c 218 -125 233 -122 240 -115 c 245 -110 247 -95 247 -79 c 247 -62 "
        "244 -44 240 -39 c 235 -34 217 -32 200 -32 c h f", [-2, -127, 249, 129]),
    "dflat": (
        "314 151 m 309 151 305 151 300 150 c 288 147 277 141 267 135 c 260 131 252 122 243 122 c 241 122 239 122 238 123 c "
        "231 125 228 132 228 140 c 228 161 234 402 234 421 c 234 432 225 437 215 437 c 202 437 186 428 184 411 c 184 411 185 "
        "274 187 135 c 172 145 155 151 136 151 c 130 151 l 125 151 120 151 116 150 c 104 147 93 141 83 135 c 75 131 68 122 "
        "59 122 c 57 122 56 122 54 123 c 47 125 43 132 43 140 c 43 161 50 402 50 421 c 50 432 41 437 31 437 c 17 437 1 428 0 "
        "411 c 0 411 5 -161 12 -170 c 15 -174 18 -175 21 -175 c 24 -175 27 -173 27 -173 c 58 -157 83 -129 106 -112 c 143 -86 "
        "171 -59 190 -35 c 192 -110 194 -167 197 -170 c 200 -174 203 -175 205 -175 c 208 -175 211 -173 211 -173 c 242 -157 "
        "266 -129 289 -113 c 379 -50 411 11 411 57 c 411 113 367 150 320 151 c h 141 -18 m 128 -42 99 -73 67 -93 c 64 -95 60 "
        "-96 58 -96 c 50 -96 47 -86 47 -80 c 47 -80 44 -21 44 18 c 44 34 45 46 46 50 c 50 63 77 85 91 93 c 100 98 109 100 "
        "117 100 c 127 100 135 97 141 90 c 151 78 157 61 157 41 c 157 23 152 2 141 -18 c h 324 -18 m 312 -42 283 -73 251 -93 "
        "c 247 -95 244 -96 242 -96 c 234 -96 231 -86 231 -80 c 231 -80 228 -11 228 27 c 228 38 228 47 229 50 c 233 63 260 85 "
        "275 93 c 284 98 293 100 301 100 c 311 100 319 97 325 90 c 334 78 340 61 340 41 c 340 23 335 3 324 -18 c h f", [-2, -177, 413, 439]),
    "dot": (
        "100 0 m 100 28 78 50 50 50 c 22 50 0 28 0 0 c 0 -28 22 -50 50 -50 c 78 -50 100 -28 100 0 c h f", [-2, -52, 102, 52]),
    "t4": (
        "362 -74 m 362 140 l 362 148 361 157 350 157 c 341 157 336 155 330 148 c 235 33 l 231 28 226 22 226 10 c 226 -74 l "
        "91 -74 l 171 -6 331 221 334 232 c 334 234 335 235 335 237 c 335 245 328 251 320 251 c 311 251 270 249 252 249 c 234 "
        "249 189 251 181 251 c 172 251 158 248 158 232 c 158 108 60 -31 30 -73 c 24 -81 l 24 -82 23 -83 23 -84 c 21 -88 20 "
        "-92 20 -95 c 20 -105 28 -112 40 -112 c 226 -112 l 226 -175 l 226 -202 204 -210 186 -210 c 170 -210 163 -219 163 "
        "-229 c 163 -239 167 -250 182 -250 c 395 -250 l 405 -250 415 -243 415 -229 c 415 -215 403 -209 393 -209 c 383 -209 "
        "362 -203 362 -171 c 362 -112 l 435 -112 l 445 -112 450 -105 450 -93 c 450 -81 446 -74 435 -74 c h f", [18, -252, 452, 253]),
}
HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556,
        556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833,
        722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556,
        556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334,
        260, 334, 584]
HELV_B = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
        556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611,
        833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556,
        611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500,
        389, 280, 389, 584]
PPQ, STEP, BAR = 480, 120, 1920                # ticks: quarter, sixteenth, bar of 4/4
W, H, M, SP = 595.28, 841.89, 48.0, 5.4        # A4, margin, staff space (points)
NW = SP * 1.18                                 # width of a black notehead
# length in sixteenths: (notehead, dot, flags)
SHAPE = {16: ("whole", 0, 0), 12: ("half", 1, 0), 8: ("half", 0, 0), 6: ("black", 1, 0), 4: ("black", 0, 0),
         3: ("black", 1, 1), 2: ("black", 0, 1), 1: ("black", 0, 2)}
# major, minor, dorian, phrygian, lydian, mixolydian, harmonic minor, penta major, penta minor, blues, chromatic
MODE_FIFTHS = [0, -3, -2, -4, 1, -1, -3, 0, -3, -3, 0]
MODE_TEXT = ["major", "minor", "dorian", "phrygian", "lydian", "mixolydian", "minor", "major", "minor", "blues", ""]
KINDS = [((0, 4, 7, 11), "maj7"), ((0, 3, 7, 10), "m7"), ((0, 4, 7, 10), "7"), ((0, 4, 7, 9), "6"), ((0, 3, 6, 10), "m7b5"),
         ((0, 3, 6, 9), "dim7"), ((0, 5, 7, 10), "7sus4"), ((0, 2, 4, 7), "add9"), ((0, 2, 3, 7), "m(add9)"), ((0, 4, 7), ""), ((0, 3, 7), "m"),
         ((0, 3, 6), "dim"), ((0, 4, 8), "aug"), ((0, 5, 7), "sus4"), ((0, 2, 7), "sus2")]
OFF, NOTES, CHORDS, BOTH = 0, 1, 2, 3


# ----------------------------------------------------------------------------- key, spelling, chords
class Key:
    """Key signature (fifths) and how to write the 12 pitches in it."""

    def __init__(self, key, scale):
        chrom = scale == 10
        self.fifths = 0 if chrom else (key * 7 + MODE_FIFTHS[scale] + 5) % 12 - 5
        lo = self.fifths - (2 if scale in (1, 2, 3, 6, 8) else 4)          # minor keys: the raised 6th and 7th are sharps
        self.sp = {}
        for n in range(lo, lo + 12):
            pc = n * 7 % 12
            n = n - 12 if n > 12 else n + 12 if n < -8 else n
            self.sp[pc] = ((n + 1) % 7, (n + 1) // 7)                      # letter in F C G D A E B, sharps (+) or flats (-)
        self.sign = {l: 1 for l in range(7) if l < self.fifths} if self.fifths > 0 else {6 - l: -1 for l in range(-self.fifths)}
        self.text = "" if chrom else f"{self.name(key)} {MODE_TEXT[scale]}"

    def name(self, pc):
        l, a = self.sp[pc % 12]
        return "FCGDAEB"[l] + ("#" * a if a > 0 else "b" * -a)

    def place(self, p):
        """MIDI note -> (step: C-1 = 0, one per line or space; letter; sharps)."""
        l, a = self.sp[p % 12]
        return (p - a) // 12 * 7 + (3, 0, 4, 1, 5, 2, 6)[l], l, a


def chord_of(ps, key):
    """Name of the chord made by these notes: the biggest chord inside them, better if the root is at the bottom."""
    pcs = {p % 12 for p in ps}
    if len(pcs) < 2:
        return ""
    low, best = min(ps) % 12, None
    if len(pcs) == 2:
        for r in pcs:
            if (r + 7) % 12 in pcs:
                return key.name(r) + "5"
        return ""
    for r in pcs:
        rel = {(p - r) % 12 for p in pcs}
        for i, (k, n) in enumerate(KINDS):
            if len(pcs) - len(k) <= 2 and rel.issuperset(k):
                s = (len(k), r == low, -i)
                if best is None or s > best[0]:
                    best = (s, key.name(r) + n)
    return best[1] if best else ""


def bar_chords(notes, a, key):
    """[(beat, name)] for the bar that starts at tick a: what sounds on every beat, or the arpeggio of the half bar / bar."""
    inside = [n for n in notes if n[0] < a + BAR and n[0] + n[1] > a - 1]
    out = []
    for h in range(4):
        t = a + h * PPQ
        c = [n[2] for n in inside if n[0] <= t + STEP and n[0] + n[1] > t + 180]
        out.append(chord_of(c, key) if len({p % 12 for p in c}) > 2 else "")
    if not any(out):
        near = lambda x, y: [n[2] for n in inside if x - 60 <= n[0] < y - 60]
        two = [near(a, a + BAR // 2), near(a + BAR // 2, a + BAR)]
        names = [chord_of(c, key) if len({p % 12 for p in c}) > 2 else "" for c in two]
        if all(names) and names[0] != names[1]:
            out[0], out[2] = names
        else:
            c = two[0] + two[1]
            out[0] = names[0] or names[1] or (chord_of(c, key) if c else "")
    return [(h, c) for h, c in enumerate(out) if c and (h == 0 or c != next((x for x in reversed(out[:h]) if x), ""))]


# ----------------------------------------------------------------------------- rhythm
def fits(s, d, rest):
    """Can one symbol of d sixteenths start at sixteenth s of the bar and still let you see the beats?"""
    if s + d > 16:
        return False
    if rest:
        return d in (16, 8, 4, 2, 1) and s % d == 0
    return (d == 1 or d == 2 and s % 4 != 3 or d == 3 and s % 4 < 2 or d == 4 and (s % 4 == 0 or s in (2, 10))
            or d == 6 and s in (0, 2, 8, 10) or d == 8 and s in (0, 4, 8) or d == 12 and s in (0, 4) or d == 16)


def split(s, l, rest=False):
    out = []
    while l > 0:
        d = next(d for d in SHAPE if d <= l and fits(s, d, rest))
        out.append((s, d))
        s, l = s + d, l - d
    return out


def voice(notes, a, b, grid):
    """The track as one line of music, rounded to the grid: a list of bars, each a list of (step, length, pitch or None, tie from, tie to)."""
    g, end = grid // STEP, (b - a) // STEP
    line = []
    for t, l, p in sorted((int((n[0] - a + grid / 2) // grid) * g, n[1], n[2]) for n in notes):
        if 0 <= t < end:
            line.append([t, min(max(g, int((l + grid / 2) // grid) * g), end - t), p])
    line.sort(key=lambda n: (n[0], -n[2]))
    mono = []
    for n in line:
        if mono:
            m = mono[-1]
            if m[0] == n[0]:                                               # same moment: the highest note stays
                continue
            if m[2] - n[2] >= 12 and m[0] + m[1] >= n[0] + n[1]:          # far below a note that is still held: not the melody
                continue
        mono.append(n)
    for i, n in enumerate(mono):
        nx = mono[i + 1][0] if i + 1 < len(mono) else (n[0] // 16 + 1) * 16
        if n[0] + n[1] > nx and i + 1 < len(mono) or 0 < nx - n[0] - n[1] <= 2:    # small holes are how you play, not rests
            n[1] = nx - n[0]
    bars, i = [], 0
    for k in range(end // 16):
        ev, s, x = [], 0, k * 16
        while i < len(mono) and mono[i][0] + mono[i][1] <= x:
            i += 1
        j = i
        while j < len(mono) and mono[j][0] < x + 16:
            t, l, p = mono[j]
            u, v = max(t, x) - x, min(t + l, x + 16) - x
            ev += [(y, d, None, 0, 0) for y, d in split(s, u - s, True)]
            q = split(u, v - u)
            ev += [(y, d, p, int(z > 0 or t < x), int(z < len(q) - 1 or t + l > x + 16)) for z, (y, d) in enumerate(q)]
            s, j = v, j + 1
        bars.append(ev + [(y, d, None, 0, 0) for y, d in split(s, 16 - s, True)])
    return bars


# ----------------------------------------------------------------------------- PDF
def esc(s):
    return s.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").decode("cp1252")


def text_w(s, size, bold=False):
    w = HELV_B if bold else HELV
    return sum(w[ord(c) - 32] if 32 <= ord(c) < 127 else 556 for c in s) * size / 1000


class Ink:
    """Drawing commands, and how far up and down they go (to leave the right space around a staff)."""

    def __init__(self):
        self.o, self.top, self.bot = [], 4 * SP, 0.0

    def see(self, *ys):
        self.top, self.bot = max(self.top, *ys), min(self.bot, *ys)

    def glyph(self, n, x, y, k=SP):
        self.o.append(f"q {k / 250:.5f} 0 0 {k / 250:.5f} {x:.2f} {y:.2f} cm /{n} Do Q")
        self.see(y + GLYPHS[n][1][3] * k / 250, y + GLYPHS[n][1][1] * k / 250)

    def line(self, x0, y0, x1, y1, w=0.7):
        self.o.append(f"{w} w {x0:.2f} {y0:.2f} m {x1:.2f} {y1:.2f} l S")
        self.see(y0, y1)

    def poly(self, *p):
        self.o.append(" ".join(f"{x:.2f} {y:.2f} {'l' if i else 'm'}" for i, (x, y) in enumerate(p)) + " f")
        self.see(*(y for _, y in p))

    def tie(self, a, b, y, up):
        v = -1 if up else 1
        y += v * SP * 0.8
        h, c, d = v * SP * (0.6 + min(0.7, (b - a) / 90)), a + (b - a) * 0.28, a + (b - a) * 0.72
        self.o.append(f"{a:.2f} {y:.2f} m {c:.2f} {y + h:.2f} {d:.2f} {y + h:.2f} {b:.2f} {y:.2f} c "
                      f"{d:.2f} {y + h * .7:.2f} {c:.2f} {y + h * .7:.2f} {a:.2f} {y:.2f} c f")
        self.see(y + h)

    def text(self, x, y, s, size, bold=False, align=0):
        """align: 0 left, 1 centre, 2 right"""
        x -= text_w(s, size, bold) * align / 2
        self.o.append(f"BT /{'FB' if bold else 'FN'} {size} Tf {x:.2f} {y:.2f} Td ({esc(s)}) Tj ET")


def pdf_bytes(pages, title):
    obj = []

    def add(b):
        obj.append(b)
        return len(obj)

    def stream(d, s):
        s, z = s.encode("cp1252"), b""
        if zlib:
            s, z = zlib.compress(s, 6), b" /Filter /FlateDecode"
        return add(b"<< " + d + z + b" /Length %d >>\nstream\n" % len(s) + s + b"\nendstream")
    add(b"<< /Type /Catalog /Pages 2 0 R >>")
    add(b"")
    f = [add(b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % n) for n in (b"Helvetica", b"Helvetica-Bold")]
    body = "\n".join(pages)
    x = {n: stream(b"/Type /XObject /Subtype /Form /BBox [%d %d %d %d]" % tuple(box), path)
         for n, (path, box) in GLYPHS.items() if f"/{n} Do" in body}
    res = add(b"<< /Font << /FN %d 0 R /FB %d 0 R >> /XObject << " % tuple(f) + b"".join(b"/%s %d 0 R " % (n.encode(), i) for n, i in x.items()) + b">> >>")
    kids = []
    for p in pages:
        c = stream(b"", p)
        kids.append(add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources %d 0 R /Contents %d 0 R >>" % (W, H, res, c)))
    obj[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(b"%d 0 R" % k for k in kids))
    info = add(b"<< /Title (" + esc(title).encode("cp1252") + b") /Creator (BrickDAW) >>")
    out, at = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n", []
    for i, b in enumerate(obj):
        at.append(len(out))
        out += b"%d 0 obj\n" % (i + 1) + b + b"\nendobj\n"
    n = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(obj) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(obj) + 1, info, n)


# ----------------------------------------------------------------------------- engraving
class Staff:
    """One track: clef, bars of rhythm, and for every note its line and the accidental to print."""

    def __init__(self, notes, name, a, b, grid, key):
        self.name, self.bars = name, voice(notes, a, b, grid)
        ps = [e[2] for bar in self.bars for e in bar if e[2] is not None]
        self.empty = not ps
        av = sum(ps) / len(ps) if ps else 71
        self.clef, up = ("bass", 0) if av < 57 else ("treble", 0)
        if av < 38:
            self.clef, up = "bass8", 12
        elif av > 88:
            self.clef, up = "treble8", -12
        ref = 25 if self.clef.startswith("bass") else 37                   # G2 / E4 on the bottom line, C-1 = 0
        self.ev = []
        for bar in self.bars:
            state, out = {}, []
            for s, d, p, tin, tout in bar:
                if p is None:
                    out.append(dict(s=s, d=d, p=None))
                    continue
                st, l, a_ = key.place(p + up)
                acc = None
                if state.get(st, key.sign.get(l, 0)) != a_ and not tin:    # tied notes don't need it again
                    acc, state[st] = {1: "sharp", -1: "flat", 0: "nat", 2: "dsharp", -2: "dflat"}[a_], a_
                out.append(dict(s=s, d=d, p=p, pos=st - ref, acc=acc, tin=tin, tout=tout))
            self.ev.append(out)

    def draw(self, k, ink, X, xs, xe, tie):
        """One bar. X: sixteenth -> x, the same for every staff. Returns the tie that goes on into the next bar."""
        ev, notes, fine = self.ev[k], [], False
        if all(e["p"] is None for e in ev):
            ink.glyph("r1", (xs + xe) / 2 - SP * 0.6, 3 * SP)
            return None
        for e in ev:
            d, x = e["d"], X[e["s"]]
            head, dot, flags = SHAPE[d]
            if e["p"] is None:
                ink.glyph("r%d" % (16 // d), x, (3 if d == 16 else 2) * SP)
                notes.append(None)
                continue
            pos = e["pos"]
            y = pos * SP / 2
            for q in list(range(-2, pos - 1, -2)) + list(range(10, pos + 1, 2)):
                w = SP * (1.69 if d == 16 else 1.18)
                ink.line(x - SP * 0.4, q * SP / 2, x + w + SP * 0.4, q * SP / 2, 0.8)
            if e["acc"]:
                ink.glyph(e["acc"], x - SP * (0.3 + GLYPHS[e["acc"]][1][2] / 250), y)
            ink.glyph(head, x, y)
            if dot:
                ink.glyph("dot", x + SP * 1.6, y + (SP / 2 if pos % 2 == 0 else 0))
            notes.append(dict(e, x=x, y=y, fl=flags))
            fine = fine or flags == 2
        groups, cur, span = [], [], 4 if fine else 8                       # beams: by beat with sixteenths, else by half bar
        for n in notes:
            if n and n["fl"] and cur and cur[-1]["s"] // span == n["s"] // span and cur[-1]["s"] + cur[-1]["d"] == n["s"]:
                cur.append(n)
            else:
                cur = [n] if n and n["fl"] else []
                if cur:
                    groups.append(cur)
        for g in groups:
            if len(g) > 1:
                self.beam(ink, g)
        for i, n in enumerate(notes):
            if not n:
                continue
            up = n.get("up", n["pos"] < 4)
            if "up" not in n and n["d"] < 16:
                x = n["x"] + (NW - 0.4 if up else 0.4)
                e = n["y"] + SP * (3.5 if up else -3.5)
                e = max(e, 2 * SP) if up else min(e, 2 * SP)               # far from the staff: the stem reaches the middle line
                ink.line(x, n["y"], x, e, 0.75)
                if n["fl"]:
                    ink.glyph(("f8" if n["fl"] == 1 else "f16") + ("u" if up else "d"), x - 0.37, e)
            if n["tin"] and i == 0:
                ink.tie(xs + SP * 0.2 if tie is None else min(xs + SP * 0.2, n["x"] - SP * 1.6), n["x"] + NW * 0.15, n["y"], up)
            if n["tout"]:
                nx = notes[i + 1] if i + 1 < len(notes) else None
                ink.tie(n["x"] + NW * 0.85, nx["x"] + NW * 0.15 if nx else xe - SP * 0.1, n["y"], up)
        return None

    @staticmethod
    def beam(ink, g):
        far = max(g, key=lambda n: abs(n["pos"] - 4))
        up = far["pos"] < 4
        sx = lambda n: n["x"] + (NW - 0.4 if up else 0.4)
        x0, x1 = sx(g[0]), sx(g[-1])
        sl = max(-SP, min(SP, (g[-1]["y"] - g[0]["y"]) * 0.4)) / (x1 - x0)
        v, ln = (1 if up else -1), 3.2 * SP
        tops = [n["y"] + v * ln - sl * (sx(n) - x0) for n in g]
        base = max(tops) if up else min(tops)
        at = lambda x, lv=0: base + sl * (x - x0) - v * lv * SP * 0.75

        def bar(a, b, lv):
            h = -v * SP * 0.5
            ink.poly((a, at(a, lv)), (b, at(b, lv)), (b, at(b, lv) + h), (a, at(a, lv) + h))
        bar(x0 - 0.37, x1 + 0.37, 0)
        for i, n in enumerate(g):
            n["up"] = up
            ink.line(sx(n), n["y"], sx(n), at(sx(n)), 0.75)
            if n["fl"] == 2:
                if i + 1 < len(g) and g[i + 1]["fl"] == 2:
                    bar(sx(n), sx(g[i + 1]), 1)
                elif not (i and g[i - 1]["fl"] == 2):
                    a = sx(n) - (SP if i and (i == len(g) - 1 or n["s"] % 2) else 0)
                    bar(a, a + SP, 1)


def bar_columns(staves, k, chords):
    """Where every sixteenth of the bar goes: [(step, room before, room after)], and the width it needs."""
    at, acc = {0}, {}
    for st in staves:
        if all(e["p"] is None for e in st.ev[k]):
            continue
        for e in st.ev[k]:
            at.add(e["s"])
            if e["p"] is not None and e["acc"]:
                acc[e["s"]] = max(acc.get(e["s"], 0), 0.5 + GLYPHS[e["acc"]][1][2] / 250)
    at.update(h * 4 for h, _ in chords)
    at = sorted(at)
    cols, end = [], at[1:] + [16]
    for s, n in zip(at, end):
        room = {1: 2.0, 2: 2.5, 3: 3.0, 4: 3.3}.get(n - s, 3.3 + (n - s - 4) * 0.28) * SP
        cols.append([s, acc.get(s, 0) * SP, room])
    for i, (h, c) in enumerate(chords):                                    # room for the chord names
        lo, hi = h * 4, chords[i + 1][0] * 4 if i + 1 < len(chords) else 16
        have, need = sum(c_[1] + c_[2] for c_ in cols if lo <= c_[0] < hi), text_w(c, CH, True) + 7
        if have < need:
            for c_ in cols:
                if lo <= c_[0] < hi:
                    c_[2] *= need / have
    return cols, sum(c[1] + c[2] for c in cols) + SP * 1.6


CH = 11                                                                    # size of the chord names


def nice(s):
    """SAW LEAD -> Saw Lead, but FM and TR-808 stay."""
    return " ".join(w if len(w) < 4 and not set(w) & set("AEIOUY") or any(c.isdigit() for c in w) else w.title() for w in s.split())


def make(song, modes, names, a, b, grid=STEP):
    """The PDF and the number of pages. modes: OFF, NOTES, CHORDS or BOTH for every track. None if there is nothing to write."""
    key = Key(song["key"], song["scale"])
    tr = song["tracks"]
    staves = [Staff(tr[i]["notes"], nice(names[i]), a, b, grid, key) for i, m in enumerate(modes) if m & NOTES]
    staves = [s for s in staves if not s.empty]
    src = next((i for i, m in enumerate(modes) if m & CHORDS), None)
    nb = (b - a) // BAR
    chords = [bar_chords(tr[src]["notes"], a + k * BAR, key) if src is not None else [] for k in range(nb)]
    if not staves and not any(chords):
        return None
    slashes = not staves                                                   # only chords: a staff with four slashes a bar
    many = len(staves) > 1
    who = [s.name for s in staves]
    sub = [", ".join(who) if len(who) < 4 else f"{len(who)} tracks"] if who else []
    if src is not None:
        cn = nice(names[src])
        sub.append("chords" if who == [cn] else f"chords from {cn}" if who else f"{cn}, chords")
    sub.append(f"bars {a // BAR + 1}-{b // BAR}" if nb > 1 else f"bar {a // BAR + 1}")
    title = nice(song["name"])
    label = min(92, max(text_w(s.name, 8) for s in staves) + 10) if many else 0
    x0, x1 = M + label, W - M
    order = [0, 1, 2, 3, 4, 5, 6][:abs(key.fifths)] if key.fifths > 0 else [6, 5, 4, 3, 2, 1, 0][:abs(key.fifths)]
    sharp_pos, flat_pos = {0: 8, 1: 5, 2: 9, 3: 6, 4: 3, 5: 7, 6: 4}, {6: 4, 5: 7, 4: 3, 3: 6, 2: 2, 1: 5, 0: 1}
    pages, page, y = [], Ink(), 0.0

    def new_page(first):
        p = Ink()
        if first:
            p.text(W / 2, H - 70, title, 22, True, 1)
            p.text(W / 2, H - 88, "  \u00b7  ".join(sub), 9.5, False, 1)
            p.glyph("black", M, H - 117, 4.6)
            p.line(M + 5.1, H - 117, M + 5.1, H - 101.5)
            p.text(M + 10, H - 119, f"= {song['bpm']}", 9.5)
            p.text(W - M, H - 119, key.text, 9.5, False, 2)
        else:
            p.text(M, H - 40, title, 9, True)
            p.text(W - M, H - 40, str(len(pages) + 1), 9, False, 2)
        p.text(W / 2, 30, "Made with BrickDAW  \u00b7  brickworldhub.com", 7.5, False, 1)
        return p, H - (138 if first else 62)
    page, y = new_page(True)
    k = 0
    cols = []
    for i in range(nb):
        if slashes:
            cols.append(([[s, 0, 4.2 * SP] for s in (0, 4, 8, 12)], 18.4 * SP))
            for h, c in chords[i]:
                cols[i][0][h // 1][2] = max(4.2 * SP, 0)
            for j, (h, c) in enumerate(chords[i]):
                nx = chords[i][j + 1][0] if j + 1 < len(chords[i]) else 4
                need = (text_w(c, CH, True) + 7) / (nx - h)
                for q in range(h, nx):
                    cols[i][0][q][2] = max(cols[i][0][q][2], need)
            cols[i] = (cols[i][0], sum(c[2] for c in cols[i][0]) + 1.6 * SP)
        else:
            cols.append(bar_columns(staves, i, chords[i]))
    while k < nb:
        head = SP * (3.6 + 1.05 * abs(key.fifths) + (2.4 if k == 0 else 0) + 0.8)
        room = x1 - x0 - head
        n = next((n for n in (4, 2) if sum(c[1] for c in cols[k:k + n]) <= room), 1)
        n = min(n, nb - k)
        need = sum(c[1] for c in cols[k:k + n])
        full = room if n in (2, 4) or need > room / 2 else max(need, room / 2)     # a short last line is not stretched
        if n == 3:
            full = max(need, room * 0.78)
        ends, x = [], x0 + head
        for c in cols[k:k + n]:
            ends.append((x, x + (c[1] + (full - need) / n if need <= full else c[1] * full / need)))
            x = ends[-1][1]
        xr = x
        # x of every column, shared by all the staves
        XS = []
        for (xs, xe), (cs, w) in zip(ends, cols[k:k + n]):
            f, x, X = (xe - xs - SP * 1.6) / (w - SP * 1.6), xs + SP * 1.2, {}
            for s, before, after in cs:
                x += before * f if f < 1 else before
                X[s] = x
                x += after * f if f < 1 else after + (f - 1) * (before + after)
            XS.append(X)
        inks = []
        for st in staves or [None]:
            ink = Ink()
            clef = st.clef if st else "treble"
            for i in range(5):
                ink.line(x0, i * SP, xr, i * SP, 0.55)
            ink.glyph(clef, x0 + SP * 0.6, SP if clef.startswith("treble") else 3 * SP)
            for j, l in enumerate(order):
                pos = (sharp_pos if key.fifths > 0 else flat_pos)[l] - (2 if clef.startswith("bass") else 0)
                ink.glyph("sharp" if key.fifths > 0 else "flat", x0 + SP * (3.6 + 1.05 * j), pos * SP / 2)
            if k == 0:
                for v in (1, 3):
                    ink.glyph("t4", x0 + SP * (3.7 + 1.05 * len(order)), v * SP)
            for i in range(n):
                if st:
                    st.draw(k + i, ink, XS[i], ends[i][0], ends[i][1], None)
                else:
                    for s in (0, 4, 8, 12):
                        ink.glyph("slash", XS[i][s], 2 * SP)
            inks.append(ink)
        gaps = [max(8.5 * SP, inks[i + 1].top - inks[i].bot + 1.6 * SP) for i in range(len(inks) - 1)]
        above = inks[0].top + (SP * 1.4 + CH if src is not None else SP * 2)
        height = above + sum(gaps) - inks[-1].bot
        if y - height < 48 and page.o and y < H - 140:
            pages.append("\n".join(page.o))
            page, y = new_page(False)
        ys = [y - above]
        for g in gaps:
            ys.append(ys[-1] - g)
        for ink, yy in zip(inks, ys):
            page.o += [f"q 1 0 0 1 0 {yy:.2f} cm"] + ink.o + ["Q"]
        t, bt = ys[0] + 4 * SP, ys[-1]
        if many:
            page.line(x0, bt, x0, t, 0.8)
            for st, yy in zip(staves, ys):
                nm = st.name
                while text_w(nm, 8) > label - 8:
                    nm = nm[:-1]
                page.text(x0 - 7, yy + 1.5 * SP, nm, 8, False, 2)
        for i, (xs, xe) in enumerate(ends):
            if k + i == nb - 1:
                page.line(xe - 4, bt, xe - 4, t, 0.8)
                page.line(xe - 1.2, bt, xe - 1.2, t, 2.4)
            else:
                page.line(xe - 0.4, bt, xe - 0.4, t, 0.8)
        cy, px = ys[0] + inks[0].top + SP * 1.4, 0
        last = ""
        for i in range(n):
            for h, c in chords[k + i]:
                if c == last:
                    continue
                last = c
                px = max(px, XS[i][h * 4])
                page.text(px, cy, c, CH, True)
                px += text_w(c, CH, True) + 5
            if not chords[k + i]:
                last = ""
        page.o.append("0.4 g")
        page.text(x0, ys[0] + 4 * SP + (SP * 1.5 if not staves or staves[0].clef != "treble8" else SP * 2.6), str(a // BAR + k + 1), 7)
        page.o.append("0 g")
        y -= height + SP * 5
        k += n
    pages.append("\n".join(page.o))
    return pdf_bytes(pages, title), len(pages)
