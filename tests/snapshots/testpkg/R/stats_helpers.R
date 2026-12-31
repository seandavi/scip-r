 #' Compute z-scores for a numeric vector
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 zscore().
 zscore <- function(x, na.rm = TRUE) {
#^^^^^^ definition scip-r cran testpkg 0.1.0 zscore().
#       kind Function
#       signature_documentation
#       > zscore(x, na.rm = TRUE)
#       documentation
#       > zscore <- function(x, na.rm = TRUE) {
#       documentation
#       > @export
#                   ^ definition local 0
#                      ^^^^^ definition local 1
   mu <- mean(x, na.rm = na.rm)
#  ^^ definition local 2
#        ^^^^ reference scip-r . base . mean().
#             ^ reference local 0
#                        ^^^^^ reference local 1
   s <- sd(x, na.rm = na.rm)
#  ^ definition local 3
#       ^^ reference scip-r . stats . sd().
#          ^ reference local 0
#                     ^^^^^ reference local 1
   structure((x - mu) / s, class = "zresult")
#  ^^^^^^^^^ reference scip-r . base . structure().
#             ^ reference local 0
#                 ^^ reference local 2
#                       ^ reference local 3
 }
#⌃ enclosing_range_end scip-r cran testpkg 0.1.0 zscore().
 
 #' Winsorize a vector at given quantiles
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 winsorize().
 winsorize <- function(x, probs = c(0.05, 0.95)) {
#^^^^^^^^^ definition scip-r cran testpkg 0.1.0 winsorize().
#          kind Function
#          signature_documentation
#          > winsorize(x, probs = c(0.05, 0.95))
#          documentation
#          > winsorize <- function(x, probs = c(0.05, 0.95)) {
#          documentation
#          > @export
#                      ^ definition local 4
#                         ^^^^^ definition local 5
#                                 ^ reference scip-r . base . c().
   qs <- stats::quantile(x, probs = probs)
#  ^^ definition local 6
#               ^^^^^^^^ reference scip-r . stats . quantile().
#                        ^ reference local 4
#                                   ^^^^^ reference local 5
   x[x < qs[1]] <- qs[1]
#  ^ reference local 4
#    ^ reference local 4
#        ^^ reference local 6
#                  ^^ reference local 6
   x[x > qs[2]] <- qs[2]
#  ^ reference local 4
#    ^ reference local 4
#        ^^ reference local 6
#                  ^^ reference local 6
   x
#  ^ reference local 4
 }
#⌃ enclosing_range_end scip-r cran testpkg 0.1.0 winsorize().
 
